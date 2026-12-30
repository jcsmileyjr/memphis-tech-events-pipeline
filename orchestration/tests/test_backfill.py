"""A backfill can never write to, or delete from, the live stores (Ticket B3, acceptance criterion 5).

No database, bucket or Kafka is used.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dags"))
import targets as t  # noqa: E402

from kafka_transport.settings import check_dataset  # noqa: E402
from orchestration import steps  # noqa: E402


def test_no_snapshot_means_a_normal_run():
    assert t.targets("", "manual__1") == t.LIVE


@pytest.mark.parametrize("snapshot", ["2026-12-12", "drill-rejected"])
def test_a_backfill_shares_nothing_with_the_live_stores(snapshot):
    where = t.targets(snapshot, "manual__2026-12-29T22:00:00+00:00")
    assert all(mine != live for mine, live in zip(where, t.LIVE))
    assert where.pg_schema == "backfill" and where.bq_dataset == "star_kafka_backfill"
    assert check_dataset(where.bq_dataset)
    assert where.topic.replace("_", "").isalnum()   # a legal topic name


def test_each_run_gets_its_own_topic_and_a_retry_keeps_it():
    assert t.targets("2026-12-12", "a").topic != t.targets("2026-12-12", "b").topic
    assert t.targets("2026-12-12", "a") == t.targets("2026-12-12", "a")


def test_the_reset_step_and_the_dag_agree_on_the_names():
    assert (steps.BACKFILL_SCHEMA, steps.BACKFILL_DATASET) == (t.BACKFILL_SCHEMA, t.BACKFILL_DATASET)


def fake_sinks(schema, dataset):
    """Stand-ins that record every attempt to touch a database."""
    touched = []
    postgres = SimpleNamespace(schema=schema, connect=lambda: touched.append("postgres"))
    bigquery = SimpleNamespace(loader=SimpleNamespace(settings=SimpleNamespace(dataset=dataset)),
                               query=lambda sql: touched.append(sql))
    return postgres, bigquery, touched


@pytest.mark.parametrize("schema,dataset", [
    (None, "star_kafka_backfill"),        # live Postgres
    ("backfill", "star_kafka"),           # live BigQuery
    ("public", "star"),
])
def test_reset_refuses_anything_but_the_backfill_copy(schema, dataset):
    postgres, bigquery, touched = fake_sinks(schema, dataset)
    with pytest.raises(SystemExit, match="Refusing"):
        steps.reset_backfill(postgres, bigquery)
    assert touched == []
