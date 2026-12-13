"""`load.py --snapshot` against a throwaway local Postgres and a MOCKED S3.

A snapshot load must go through the same load path as a normal load, so the existing guards
(half-size guard, soft deletes, catch-all group) apply. Skipped unless TEST_DATABASE_URL is
set (see the `db` fixture in conftest.py). All data is synthetic.
"""

import json
import logging
import re
import sys

import boto3
import pytest
from moto import mock_aws

import load
import snapshots

pytestmark = pytest.mark.db

KEY = "2026-12-12"
BUCKET = "test-snapshots"


@pytest.fixture
def bucket(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        monkeypatch.setenv(snapshots.ENV_BUCKET, BUCKET)
        monkeypatch.setenv(snapshots.ENV_ACCESS_KEY, "TESTKEYID0000000000")
        monkeypatch.setenv(snapshots.ENV_SECRET_KEY, "test-secret-value")
        yield


def put_clean_snapshot(rows: list[dict], key: str = KEY) -> None:
    snapshots.write_snapshot("clean", key, {snapshots.clean_filename(key): json.dumps(rows).encode("utf-8")})


def run_main(monkeypatch, caplog, *args) -> tuple[int, int, int]:
    """Run load.main() with these arguments; return (inserted, updated, deactivated) from its log line."""
    monkeypatch.setattr(sys, "argv", ["load.py", *args])
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="load"):
        load.main()
    match = re.search(r"(\d+) inserted, (\d+) updated, (\d+) flagged", caplog.text)
    assert match, caplog.text
    return tuple(int(n) for n in match.groups())


def query(db, sql, params=None):
    with db() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


FACT_COLUMNS = ("event_id, date_key, event_date, event_time, event_type_id, event_category_id, group_id, "
                "name, description, short_intro, created_at, updated_at, is_active")


def test_snapshot_load_equals_a_normal_load_and_a_second_one_inserts_nothing(
        db, bucket, small_events, monkeypatch, caplog):
    from conftest import SMALL_FIXTURE

    assert run_main(monkeypatch, caplog, "--file", str(SMALL_FIXTURE)) == (5, 0, 0)
    normal = query(db, f"SELECT {FACT_COLUMNS} FROM fact_events ORDER BY event_id")

    with db() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM fact_events")
        conn.commit()

    put_clean_snapshot(small_events)
    assert run_main(monkeypatch, caplog, "--snapshot", KEY) == (5, 0, 0)  # all five inserted again
    assert query(db, f"SELECT {FACT_COLUMNS} FROM fact_events ORDER BY event_id") == normal

    assert run_main(monkeypatch, caplog, "--snapshot", KEY) == (0, 5, 0)  # second identical load: 0 inserted
    assert query(db, "SELECT count(*) FROM fact_events") == [(5,)]


def test_blank_group_goes_to_the_catch_all_group(db, bucket, small_events, monkeypatch, caplog):
    put_clean_snapshot(small_events)
    run_main(monkeypatch, caplog, "--snapshot", KEY)
    assert query(db, "SELECT group_id FROM fact_events WHERE event_id = 'fixture-evt-3'") == [
        (load.CATCH_ALL_GROUP_ID,)
    ]


def test_events_missing_from_a_snapshot_are_soft_deleted_not_removed(db, bucket, small_events, monkeypatch, caplog):
    put_clean_snapshot(small_events)
    run_main(monkeypatch, caplog, "--snapshot", KEY)

    put_clean_snapshot(small_events[:4], key="2026-12-19")  # one event gone from the source
    assert run_main(monkeypatch, caplog, "--snapshot", "2026-12-19") == (0, 4, 1)
    assert query(db, "SELECT count(*), count(*) FILTER (WHERE is_active) FROM fact_events") == [(5, 4)]
    assert query(db, "SELECT is_active FROM fact_events WHERE event_id = 'fixture-evt-5'") == [(False,)]


def test_half_size_guard_applies_to_a_snapshot_load(db, bucket, small_events, monkeypatch, caplog):
    put_clean_snapshot(small_events)
    run_main(monkeypatch, caplog, "--snapshot", KEY)

    put_clean_snapshot(small_events[:1], key="2026-12-19")  # 1 of 5 active: a partial extract
    with pytest.raises(RuntimeError, match="aborting so a partial extract cannot deactivate"):
        run_main(monkeypatch, caplog, "--snapshot", "2026-12-19")
    assert query(db, "SELECT count(*) FILTER (WHERE is_active) FROM fact_events") == [(5,)]
