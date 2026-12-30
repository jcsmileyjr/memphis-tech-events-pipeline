"""Publish one message per row of a clean events file, keyed by event_id.

    python -m kafka_transport.produce              # newest data/clean/events_clean_*.json
    python -m kafka_transport.produce --file PATH
    python -m kafka_transport.produce --snapshot 2026-12-12   # clean/<key> from the snapshot bucket

Every row is sent, good or bad. The consumers decide, so bad rows reach the dead-letter topic.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from confluent_kafka import Producer

import load
import snapshots
from kafka_transport.settings import ROOT, SCHEMA_VERSION, Settings, load_settings


def to_message(row: dict) -> tuple[Optional[bytes], bytes]:
    event_id = row.get("event_id") if isinstance(row, dict) else None
    key = str(event_id).strip().encode("utf-8") if event_id else None
    return key, json.dumps(row, ensure_ascii=False).encode("utf-8")


def send(settings: Settings, messages: list[tuple[Optional[bytes], bytes]]) -> None:
    """Send (key, value) pairs and wait until the broker has confirmed every one."""
    producer = Producer({"bootstrap.servers": settings.bootstrap, "enable.idempotence": True})
    failures = []

    def delivered(error, _message):
        if error is not None:
            failures.append(str(error))

    for key, value in messages:
        producer.produce(settings.topic, key=key, value=value,
                         headers={"schema_version": SCHEMA_VERSION}, on_delivery=delivered)
        producer.poll(0)
    unsent = producer.flush(30)
    if unsent or failures:
        raise RuntimeError(f"{unsent + len(failures)} message(s) were not confirmed: {failures[:1]}")


def snapshot_rows(key: str) -> list:
    """The rows of clean/<key> in the snapshot bucket, checksums verified."""
    files = snapshots.read_snapshot("clean", key)
    name = snapshots.clean_filename(key)
    if name not in files:
        raise snapshots.SnapshotError(f"Snapshot clean/{key} does not contain {name}")
    return json.loads(files[name].decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", type=Path, help="clean JSON file (default: newest in data/clean)")
    source.add_argument("--snapshot", metavar="KEY", help="clean data of this snapshot, from the bucket")
    args = parser.parse_args()

    if args.snapshot:
        try:
            rows = snapshot_rows(args.snapshot)
        except snapshots.SnapshotError as exc:
            sys.exit(str(exc))
        name = f"snapshot clean/{args.snapshot}"
    else:
        path = args.file or ROOT / load.latest_clean_file()
        rows = json.loads(path.read_text(encoding="utf-8"))
        name = path.name
    if not isinstance(rows, list) or not rows:
        sys.exit(f"{name} is empty or not a JSON array")

    settings = load_settings()
    send(settings, [to_message(row) for row in rows])
    print(f"sent {len(rows)} message(s) from {name} to {settings.topic}")


if __name__ == "__main__":
    main()
