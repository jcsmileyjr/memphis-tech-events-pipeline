"""Read events from Kafka and load them into one warehouse.

    python -m kafka_transport.consume --sink postgres            # group events-to-postgres
    python -m kafka_transport.consume --sink bigquery            # group events-to-bigquery
    add --until-caught-up to stop once there is nothing left to read

For each batch, in this order:
    1. check every message   2. send bad ones to the dead-letter topic and wait
    3. write good ones in one transaction   4. commit the offsets
A crash between 3 and 4 means the batch is read again, and the upsert makes that harmless.
A database outage stops the consumer without committing; bad-message handling is not involved.

Test-only switch: KAFKA_CRASH_AFTER_BATCHES=N hard-stops the process right after the Nth
database write, before its offsets are committed.
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone

from confluent_kafka import Consumer, KafkaException, Producer

import load
from kafka_transport import validate
from kafka_transport.settings import GROUPS_FILE, Settings, SettingsError, load_settings

log = logging.getLogger("consume")

CRASH_EXIT_CODE = 70
SINKS = ("postgres", "bigquery")


def make_sink(name: str):
    if name == "postgres":
        from kafka_transport.sink_postgres import PostgresSink

        return PostgresSink.from_env()
    from kafka_transport.sink_bigquery import BigQuerySink

    return BigQuerySink.from_env()


def split_batch(messages, known_groups: set[int]):
    """(events to write, [(message, reason)]). A repeated event_id keeps the last one."""
    good, bad = {}, []
    for message in messages:
        try:
            event = validate.check(message.key(), message.value(), known_groups)
        except validate.Rejected as exc:
            bad.append((message, str(exc)))
        else:
            good[event.event_id] = event
    return list(good.values()), bad


def send_rejected(producer: Producer, settings: Settings, group: str, bad) -> None:
    """Forward the original bytes with the reason. Raises unless the broker confirmed all of them."""
    failures = []

    def delivered(error, _message):
        if error is not None:
            failures.append(str(error))

    for message, reason in bad:
        headers = {
            "reason": reason,
            "consumer_group": group,
            "source_topic": message.topic(),
            "source_partition": str(message.partition()),
            "source_offset": str(message.offset()),
            "rejected_at": datetime.now(timezone.utc).isoformat(),
        }
        producer.produce(settings.rejected_topic, key=message.key(), value=message.value(),
                         headers=headers, on_delivery=delivered)
        log.warning("rejected partition %s offset %s: %s", message.partition(), message.offset(), reason)
    if producer.flush(30) or failures:
        raise RuntimeError(f"could not write to {settings.rejected_topic}; nothing was committed")


def write_with_retry(sink, events, attempts: int) -> None:
    for attempt in range(1, attempts + 1):
        try:
            sink.write(events)
            return
        except Exception as exc:
            log.error("database write failed (attempt %s of %s): %s: %s",
                      attempt, attempts, type(exc).__name__, str(exc).strip()[:300])
            if attempt == attempts:
                raise
            time.sleep(2 ** (attempt - 1))


def caught_up(consumer: Consumer) -> bool:
    assigned = consumer.assignment()
    if not assigned:
        return False
    for partition in consumer.committed(assigned, timeout=10):
        low, high = consumer.get_watermark_offsets(partition, timeout=10)
        position = partition.offset if partition.offset >= 0 else low
        if position < high:
            return False
    return True


def run(sink, settings: Settings, group: str, batch_size: int = 500, until_caught_up: bool = False,
        attempts: int = 3, crash_after: int = 0) -> None:
    known_groups = {g["id"] for g in load.read_groups(GROUPS_FILE)}
    consumer = Consumer({
        "bootstrap.servers": settings.bootstrap,
        "group.id": group,
        "enable.auto.commit": False,
        "auto.offset.reset": "earliest",
        "session.timeout.ms": 6000,  # a killed consumer is noticed quickly
    })
    producer = Producer({"bootstrap.servers": settings.bootstrap, "enable.idempotence": True})
    consumer.subscribe([settings.topic])
    read = written = rejected = writes = 0
    try:
        while True:
            messages = consumer.consume(num_messages=batch_size, timeout=1.0)
            if not messages:
                if until_caught_up and caught_up(consumer):
                    break
                continue
            for message in messages:
                if message.error():
                    raise KafkaException(message.error())
            events, bad = split_batch(messages, known_groups)
            if bad:
                send_rejected(producer, settings, group, bad)
            if events:
                write_with_retry(sink, events, attempts)
                writes += 1
                if crash_after and writes == crash_after:
                    log.warning("test crash after write %s, before committing offsets", writes)
                    logging.shutdown()
                    os._exit(CRASH_EXIT_CODE)
            consumer.commit(asynchronous=False)
            read += len(messages)
            written += len(events)
            rejected += len(bad)
            log.info("batch done: %s read, %s written, %s rejected", len(messages), len(events), len(bad))
    finally:
        consumer.close()
        log.info("totals: %s read, %s written, %s rejected", read, written, rejected)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sink", choices=SINKS, required=True)
    parser.add_argument("--group", help="consumer group (default: events-to-<sink>)")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--until-caught-up", action="store_true")
    args = parser.parse_args()

    settings = load_settings()
    try:
        sink = make_sink(args.sink)
    except SettingsError as exc:
        sys.exit(str(exc))
    try:
        run(sink, settings, args.group or f"events-to-{args.sink}", args.batch_size, args.until_caught_up,
            attempts=int(os.getenv("KAFKA_DB_ATTEMPTS") or 3),
            crash_after=int(os.getenv("KAFKA_CRASH_AFTER_BATCHES") or 0))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        sys.exit(f"stopped without committing the last batch: {type(exc).__name__}")


if __name__ == "__main__":
    main()
