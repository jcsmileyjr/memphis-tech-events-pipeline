"""One test per acceptance criterion of ticket B2, plus the database-outage rule."""

import re
import subprocess

import pytest

pytest.importorskip("confluent_kafka")

from confluent_kafka import Consumer, TopicPartition  # noqa: E402

from kafka_transport import compare  # noqa: E402
from kafka_transport.consume import CRASH_EXIT_CODE  # noqa: E402
from kafka_transport.produce import send, to_message  # noqa: E402
from kafka_transport.tests.conftest import make_rows  # noqa: E402

BOTH_SINKS = pytest.mark.parametrize("harness", ["postgres", "bigquery"], indirect=True)


def _consumer(harness, group: str) -> Consumer:
    return Consumer({"bootstrap.servers": harness.settings.bootstrap, "group.id": group,
                     "enable.auto.commit": False, "auto.offset.reset": "earliest"})


def committed_total(harness) -> int:
    consumer = _consumer(harness, harness.group)
    partitions = [TopicPartition(harness.settings.topic, p) for p in range(3)]
    total = sum(max(p.offset, 0) for p in consumer.committed(partitions, timeout=10))
    consumer.close()
    return total


def rewind(harness) -> None:
    """Move the group back to offset 0 on every partition (the consumer must be stopped)."""
    consumer = _consumer(harness, harness.group)
    consumer.commit(offsets=[TopicPartition(harness.settings.topic, p, 0) for p in range(3)],
                    asynchronous=False)
    consumer.close()


def rejected_messages(harness) -> list:
    consumer = _consumer(harness, f"{harness.group}-reader")
    partition = TopicPartition(harness.settings.rejected_topic, 0, 0)
    consumer.assign([partition])
    _, high = consumer.get_watermark_offsets(partition, timeout=10)
    found = []
    for _ in range(30):
        if len(found) >= high:
            break
        found += consumer.consume(num_messages=high - len(found), timeout=1.0)
    consumer.close()
    return found


def total_lag(harness) -> int:
    output = subprocess.run(["docker", "exec", "mtsn-redpanda", "rpk", "group", "describe", harness.group],
                            capture_output=True, text=True, timeout=60, check=True).stdout
    print(output)
    return int(re.search(r"TOTAL-LAG\s+(\d+)", output).group(1))


@BOTH_SINKS
def test_replay_from_offset_zero_gives_identical_tables(harness):
    send(harness.settings, [to_message(r) for r in make_rows(20)])
    harness.consume()
    first = compare.fingerprint(harness.table())
    assert first[0] == 20

    rewind(harness)
    log = harness.consume()  # replay on top of the rows
    assert "totals: 20 read" in log
    assert compare.fingerprint(harness.table()) == first

    harness.empty_table()
    rewind(harness)
    harness.consume()  # rebuild from nothing
    assert compare.fingerprint(harness.table()) == first


@BOTH_SINKS
def test_killed_consumer_resumes_without_duplicates(harness):
    send(harness.settings, [to_message(r) for r in make_rows(30)])

    # Hard stop right after the 3rd database write, before its offsets are committed.
    harness.consume(batch_size=5, expect=CRASH_EXIT_CODE, KAFKA_CRASH_AFTER_BATCHES="3")
    committed = committed_total(harness)
    stored = len(harness.table())
    assert 0 < committed < stored < 30, "the crash should leave rows written but not committed"

    log = harness.consume(batch_size=5)
    assert f"totals: {30 - committed} read" in log  # the uncommitted batch was read again
    ids = [row[0] for row in harness.table()]
    assert len(ids) == len(set(ids)) == 30
    assert committed_total(harness) == 30


@BOTH_SINKS
def test_poison_messages_land_in_the_dead_letter_topic(harness):
    good = make_rows(6)
    poison = [
        (b"poison-1", b"this is not JSON"),
        to_message(good[0] | {"event_id": "poison-2", "event_type": "Telepathy"}),
        to_message(good[0] | {"event_id": "poison-3", "group_id": 999999}),
    ]
    send(harness.settings, [to_message(r) for r in good[:3]] + poison + [to_message(r) for r in good[3:]])

    harness.consume()  # exit code 0: bad messages did not stop it

    assert sorted(row[0] for row in harness.table()) == sorted(r["event_id"] for r in good)
    rejected = rejected_messages(harness)
    assert sorted(m.value() for m in rejected) == sorted(value for _, value in poison)
    for message in rejected:
        headers = dict(message.headers())
        assert headers["reason"] and headers["consumer_group"].decode() == harness.group
    assert committed_total(harness) == 9


def test_consumer_lag_is_shown(harness):
    # 30 ids reach all 3 partitions, so the group has a committed offset on each one.
    send(harness.settings, [to_message(r) for r in make_rows(30)])
    harness.consume()
    assert total_lag(harness) == 0

    send(harness.settings, [to_message(r) for r in make_rows(7)])
    assert total_lag(harness) == 7
    harness.consume()
    assert total_lag(harness) == 0


def test_database_outage_commits_nothing_and_rejects_nothing(harness):
    send(harness.settings, [to_message(r) for r in make_rows(5)])
    harness.consume(expect=1, KAFKA_PG_URL="postgresql://nobody:x@127.0.0.1:1/none", KAFKA_DB_ATTEMPTS="2")
    assert committed_total(harness) == 0
    assert rejected_messages(harness) == []

    harness.consume()  # the database is back: the same rows load
    assert len(harness.table()) == 5
