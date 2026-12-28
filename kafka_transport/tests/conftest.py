"""Setup for the Kafka tests. They are outside tests/, so the Friday run never collects them.

The acceptance tests need KAFKA_IT=1, a running Redpanda and TEST_DATABASE_URL (local only).
BigQuery variants also need KAFKA_BQ_IT=1; they only ever use the dataset star_kafka_test.
Each test gets its own topics, consumer groups and Postgres schema, so demo data is untouched.
"""

import copy
import json
import os
import subprocess
import sys
import uuid

import pytest
from dotenv import dotenv_values

from kafka_transport.settings import ROOT, Settings, check_local_postgres

BQ_TEST_DATASET = "star_kafka_test"
FIXTURE = ROOT / "tests" / "fixtures" / "events_clean_small.json"


def make_rows(count: int) -> list[dict]:
    """`count` valid events with distinct ids, built from the 5-event fixture."""
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows = []
    for n in range(count):
        row = copy.deepcopy(base[n % len(base)])
        row["event_id"] = f"kafka-test-{n:03d}"
        rows.append(row)
    return rows


class Harness:
    def __init__(self, sink_name: str, settings: Settings, env: dict):
        self.sink_name = sink_name
        self.settings = settings
        self.env = env
        self.group = f"{settings.topic}-to-{sink_name}"
        self.sink = None

    def consume(self, *, batch_size: int = 500, expect: int = 0, **extra_env) -> str:
        """Run a real consumer process until it has read everything. Returns its log."""
        done = subprocess.run(
            [sys.executable, "-m", "kafka_transport.consume", "--sink", self.sink_name,
             "--group", self.group, "--batch-size", str(batch_size), "--until-caught-up"],
            cwd=ROOT, env={**self.env, **extra_env}, capture_output=True, text=True, timeout=240,
        )
        assert done.returncode == expect, f"exit {done.returncode}, expected {expect}:\n{done.stderr[-3000:]}"
        return done.stderr

    def table(self) -> list:
        from kafka_transport import compare

        if self.sink_name == "postgres":
            return compare.postgres_rows(self.sink)
        return compare.bigquery_rows(self.sink)

    def empty_table(self) -> None:
        sql = "DELETE FROM fact_events WHERE TRUE"
        if self.sink_name == "postgres":
            conn = self.sink.connect()
            with conn, conn.cursor() as cur:
                cur.execute(sql)
            conn.close()
        else:
            self.sink.query(sql)


@pytest.fixture
def harness(request, monkeypatch):
    sink_name = getattr(request, "param", "postgres")
    if os.getenv("KAFKA_IT") != "1":
        pytest.skip("set KAFKA_IT=1 (and start Redpanda) to run the Kafka acceptance tests")
    if sink_name == "bigquery" and os.getenv("KAFKA_BQ_IT") != "1":
        pytest.skip("set KAFKA_BQ_IT=1 to run against the BigQuery test dataset")

    from confluent_kafka.admin import AdminClient

    from kafka_transport.topics import create_topics

    run_id = uuid.uuid4().hex[:8]
    settings = Settings(topic=f"test-{run_id}", rejected_topic=f"test-{run_id}.rejected")
    env = {
        **os.environ,
        "KAFKA_BOOTSTRAP": settings.bootstrap,
        "KAFKA_TOPIC": settings.topic,
        "KAFKA_REJECTED_TOPIC": settings.rejected_topic,
        "KAFKA_CRASH_AFTER_BATCHES": "",
        "PYTHONUTF8": "1",
    }
    create_topics(settings)
    h = Harness(sink_name, settings, env)
    cleanup = []
    try:
        if sink_name == "postgres":
            cleanup.append(_postgres(h, run_id))
        else:
            _bigquery(h, monkeypatch)
        yield h
    finally:
        for undo in cleanup:
            undo()
        admin = AdminClient({"bootstrap.servers": settings.bootstrap})
        for future in admin.delete_topics([settings.topic, settings.rejected_topic]).values():
            future.result()


def _postgres(h: Harness, run_id: str):
    """A throwaway schema in the local TEST_DATABASE_URL database. Returns the function that drops it."""
    import psycopg2

    from kafka_transport.sink_postgres import PostgresSink

    url = os.getenv("TEST_DATABASE_URL") or dotenv_values(ROOT / ".env").get("TEST_DATABASE_URL") or ""
    check_local_postgres(url, "TEST_DATABASE_URL")
    schema = f"test_kafka_{run_id}"

    def run(sql: str) -> None:
        conn = psycopg2.connect(url, connect_timeout=5)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.close()

    run(f'CREATE SCHEMA "{schema}"')
    h.env.update(KAFKA_PG_URL=url, KAFKA_PG_SCHEMA=schema)
    h.sink = PostgresSink(url, schema)
    return lambda: run(f'DROP SCHEMA "{schema}" CASCADE')


def _bigquery(h: Harness, monkeypatch) -> None:
    """Start each test with empty tables in star_kafka_test."""
    from kafka_transport.sink_bigquery import TABLES, BigQuerySink

    h.env["KAFKA_BQ_DATASET"] = BQ_TEST_DATASET
    monkeypatch.setenv("KAFKA_BQ_DATASET", BQ_TEST_DATASET)
    h.sink = BigQuerySink.from_env()
    h.sink.query("\n".join(f"DROP TABLE IF EXISTS {table};" for table in TABLES))
    h.sink.init()
