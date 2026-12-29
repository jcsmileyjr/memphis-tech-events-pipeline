"""The DAG steps that had no command of their own (Ticket B3). Runs inside the task image.

    python orchestration/steps.py bucket              # save today's raw and clean snapshots (strict)
    python orchestration/steps.py publish --key KEY   # snapshot clean/KEY -> Kafka
    python orchestration/steps.py reconcile           # the two sinks must hold the same data
    python orchestration/steps.py reconcile --facts-only   # backfill: event tables only, no dbt marts
    python orchestration/steps.py reset-backfill      # empty the backfill copy (never the live tables)

bucket and publish print their result as the LAST line: Airflow passes that line to the next task.
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import snapshots  # noqa: E402

log = logging.getLogger("steps")

RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
BQ_MARTS_DATASET = "analytics_kafka"
# The only places reset-backfill may delete. Same names as orchestration/dags/targets.py.
BACKFILL_SCHEMA = "backfill"
BACKFILL_DATASET = "star_kafka_backfill"


# ---------------------------------------------------------------------------
# bucket
# ---------------------------------------------------------------------------

def _newest(folder: Path, pattern: str) -> Path:
    files = sorted(folder.glob(pattern))
    if not files:
        sys.exit(f"No {pattern} in {folder}")
    return files[-1]


def bucket(raw_dir: Path = RAW_DIR, clean_dir: Path = CLEAN_DIR) -> str:
    """Save the newest raw and clean files as snapshots and return the key.

    Unlike the pipeline's own snapshot hook, this FAILS if the clean data cannot be saved, because
    the next step publishes from the bucket. An existing snapshot is never replaced: the same clean
    data is fine (a retry), different data is an error.
    """
    raw = _newest(raw_dir, "events_[0-9]*.json")
    clean = _newest(clean_dir, "events_clean_*.json")
    key = snapshots.key_from_filename(clean)
    if snapshots.key_from_filename(raw) != key:
        sys.exit(f"Newest raw file ({raw.name}) and clean file ({clean.name}) are from different days")

    for layer, path in (("raw", raw), ("clean", clean)):
        data = path.read_bytes()
        try:
            snapshots.write_snapshot(layer, key, {path.name: data})
            log.info("Snapshot %s/%s written", layer, key)
        except snapshots.SnapshotExists:
            # Raw holds the time of the pull, so it always differs; the first one is kept.
            if layer == "clean" and snapshots.read_snapshot(layer, key).get(path.name) != data:
                sys.exit(f"Snapshot clean/{key} already exists with DIFFERENT data. It was not changed. "
                         "See docs/runbook.md.")
            log.info("Snapshot %s/%s already exists; kept", layer, key)
    return key


# ---------------------------------------------------------------------------
# publish
# ---------------------------------------------------------------------------

def publish(key: str) -> str:
    """Send clean/<key> to Kafka. Returns JSON with the positions the sensor needs."""
    from confluent_kafka import Consumer, TopicPartition

    from kafka_transport.produce import send, snapshot_rows, to_message
    from kafka_transport.settings import load_settings
    from kafka_transport.topics import create_topics

    settings = load_settings()
    create_topics(settings)
    rows = snapshot_rows(key)
    if not isinstance(rows, list) or not rows:
        sys.exit(f"Snapshot clean/{key} is empty or not a JSON array")

    # Used only to ask where the topics end; it never subscribes or commits.
    reader = Consumer({"bootstrap.servers": settings.bootstrap, "group.id": "airflow-offsets"})

    def end_of(topic: str, partition: int) -> int:
        return reader.get_watermark_offsets(TopicPartition(topic, partition), timeout=10)[1]

    try:
        rejected_start = end_of(settings.rejected_topic, 0)
        send(settings, [to_message(row) for row in rows])
        partitions = reader.list_topics(settings.topic, timeout=10).topics[settings.topic].partitions
        end = {str(p): end_of(settings.topic, p) for p in partitions}
    finally:
        reader.close()
    log.info("sent %s message(s) from snapshot clean/%s to %s", len(rows), key, settings.topic)
    return json.dumps({"key": key, "sent": len(rows), "end": end, "rejected_start": rejected_start})


# ---------------------------------------------------------------------------
# reset-backfill
# ---------------------------------------------------------------------------

def reset_backfill(postgres=None, bigquery=None) -> None:
    """Empty the backfill copy, so it holds exactly one snapshot. Deletes nothing anywhere else."""
    from kafka_transport.sink_bigquery import TABLES, BigQuerySink
    from kafka_transport.sink_postgres import PostgresSink

    postgres = postgres or PostgresSink.from_env()
    bigquery = bigquery or BigQuerySink.from_env()
    # Check BOTH before deleting anything.
    if postgres.schema != BACKFILL_SCHEMA or bigquery.loader.settings.dataset != BACKFILL_DATASET:
        sys.exit(f"Refusing to delete: reset-backfill only works on schema {BACKFILL_SCHEMA!r} and "
                 f"dataset {BACKFILL_DATASET!r}")

    conn = postgres.connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {BACKFILL_SCHEMA} CASCADE")
            cur.execute(f"CREATE SCHEMA {BACKFILL_SCHEMA}")
    finally:
        conn.close()
    bigquery.query("\n".join(f"DROP TABLE IF EXISTS {table};" for table in TABLES))
    log.info("emptied Postgres schema %s and BigQuery dataset %s", BACKFILL_SCHEMA, BACKFILL_DATASET)


# ---------------------------------------------------------------------------
# reconcile
# ---------------------------------------------------------------------------

def reconcile(facts_only: bool = False) -> None:
    """Event tables: same count and fingerprint. dbt marts: same keys and values.

    facts_only is for a backfill, which does not build marts.
    """
    import reconcile_marts
    from psycopg2.extras import RealDictCursor

    from kafka_transport import compare
    from kafka_transport.sink_bigquery import BigQuerySink
    from kafka_transport.sink_postgres import PostgresSink

    postgres = PostgresSink.from_env()  # refuses anything but this computer
    bigquery = BigQuerySink.from_env()
    failed = []

    facts = {"postgres": compare.fingerprint(compare.postgres_rows(postgres)),
             "bigquery": compare.fingerprint(compare.bigquery_rows(bigquery))}
    for name, (count, digest) in facts.items():
        print(f"fact_events {name:9} rows={count} sha256={digest}")
    if facts["postgres"] != facts["bigquery"]:
        failed.append("fact_events")

    if facts_only:
        if failed:
            sys.exit(f"The two sinks differ: {', '.join(failed)}")
        print("RESULT: both sinks hold the same event data")
        return

    project = bigquery.loader.settings.project
    conn = postgres.connect()
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            for name, spec in reconcile_marts.SPECS.items():
                cur.execute(f'SELECT * FROM analytics."{name}" ORDER BY {spec["order_by"]}')
                pg_rows = [dict(row) for row in cur.fetchall()]
                bq_rows = [dict(row.items()) for row in bigquery.query(
                    f"SELECT * FROM `{project}.{BQ_MARTS_DATASET}.{name}` ORDER BY {spec['order_by']}")]
                result = reconcile_marts.compare(name, bq_rows, pg_rows)
                print(reconcile_marts.report(result))
                if not result.ok:
                    failed.append(name)
    finally:
        conn.close()

    if failed:
        sys.exit(f"The two sinks differ: {', '.join(failed)}")
    print("RESULT: both sinks hold the same data")


def main() -> None:
    # stdout, not the default stderr: Docker can deliver the two streams out of order, and then a
    # log line, not the result, would be the last line.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="step", required=True)
    sub.add_parser("bucket")
    sub.add_parser("publish").add_argument("--key", required=True)
    sub.add_parser("reconcile").add_argument("--facts-only", action="store_true")
    sub.add_parser("reset-backfill")
    args = parser.parse_args()

    if args.step == "reconcile":
        reconcile(args.facts_only)
        return
    if args.step == "reset-backfill":
        reset_backfill()
        return
    result = bucket() if args.step == "bucket" else publish(args.key)
    print(result, flush=True)  # must stay the last line: Airflow reads it


if __name__ == "__main__":
    main()
