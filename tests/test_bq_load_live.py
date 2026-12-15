"""bq_load.py against a REAL BigQuery test dataset. Mirrors tests/test_load_db.py (Postgres).

Skipped unless you opt in by setting, in the shell that runs pytest:
    BQ_PROJECT=<your project>   BQ_TEST_DATASET=star_test
Refuses to run (a failure, not a skip) unless the dataset name ends in "_test", so it can never
touch the real `star` dataset. It never reads .env. Credentials are Application Default
Credentials (the impersonated loader service account); no key file.

Each run drops and re-creates the loader's tables inside the test dataset, so it starts empty.
Cost: a few tiny queries, capped by BQ_MAX_BYTES_BILLED (default 100 MiB each).
"""

import copy
import os

import pytest

import bq_load
import load

pytestmark = pytest.mark.bigquery

TABLES = ["fact_events", "dim_date", "dim_group", "dim_event_category", "dim_event_type",
          bq_load.STAGE_EVENTS, bq_load.STAGE_GROUPS]


@pytest.fixture
def bq_live():
    project = os.getenv("BQ_PROJECT", "").strip()
    dataset = os.getenv("BQ_TEST_DATASET", "").strip()
    if not project or not dataset:
        pytest.skip("BQ_PROJECT and BQ_TEST_DATASET are not set")
    if not dataset.endswith("_test"):
        pytest.fail(f"BQ_TEST_DATASET {dataset!r} does not end in '_test'. Refusing to run against it.")
    pytest.importorskip("google.cloud.bigquery")

    settings = bq_load.Settings(project=project, dataset=dataset,
                                max_bytes_billed=bq_load.load_settings(
                                    {"BQ_PROJECT": project, "BQ_MAX_BYTES_BILLED": os.getenv("BQ_MAX_BYTES_BILLED", "")}
                                ).max_bytes_billed)
    bq = bq_load.get_bigquery()
    client = bq_load.make_client(settings, bq)
    loader = bq_load.BigQueryLoader(settings, client, bq)

    drops = "\n".join(f"DROP TABLE IF EXISTS {t};" for t in TABLES)
    client.query(drops, job_config=loader._query_config()).result()
    loader.init()
    loader.run_sql = lambda sql: list(client.query(sql, job_config=loader._query_config()).result())
    return loader


def run_load(loader, rows) -> tuple[int, int, int]:
    events, present_ids = load.parse_events(rows, "test")
    return loader.load(events, present_ids, load.read_groups())


def test_rerun_inserts_nothing_updates_everything_and_applies_changes(bq_live, small_events):
    assert run_load(bq_live, small_events) == (5, 0, 0)
    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM fact_events")[0]["n"] == 5

    changed = copy.deepcopy(small_events)
    changed[0]["name"] = "Fixture Event 1 (renamed)"
    assert run_load(bq_live, changed) == (0, 5, 0)

    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM fact_events")[0]["n"] == 5
    assert bq_live.run_sql("SELECT name FROM fact_events WHERE event_id = 'fixture-evt-1'")[0]["name"] == \
        "Fixture Event 1 (renamed)"
    # blank time and blank group were stored honestly, not with placeholders
    assert bq_live.run_sql("SELECT event_time FROM fact_events WHERE event_id = 'fixture-evt-2'")[0]["event_time"] is None
    assert bq_live.run_sql("SELECT group_id FROM fact_events WHERE event_id = 'fixture-evt-3'")[0]["group_id"] == \
        load.CATCH_ALL_GROUP_ID


def test_event_missing_from_a_later_snapshot_is_deactivated_not_deleted(bq_live, small_events):
    assert run_load(bq_live, small_events) == (5, 0, 0)
    assert run_load(bq_live, small_events[:4]) == (0, 4, 1)
    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM fact_events")[0]["n"] == 5  # never deleted
    assert [r["event_id"] for r in bq_live.run_sql("SELECT event_id FROM fact_events WHERE NOT is_active")] == \
        ["fixture-evt-5"]
    # it comes back when it reappears in the source
    assert run_load(bq_live, small_events) == (0, 5, 0)
    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM fact_events WHERE is_active")[0]["n"] == 5


def test_guard_refuses_a_too_small_snapshot_and_rolls_back(bq_live, small_events):
    assert run_load(bq_live, small_events) == (5, 0, 0)

    tiny = copy.deepcopy(small_events[:2])  # 2 of 5 active is under half
    tiny[0]["name"] = "Should Not Be Saved"
    with pytest.raises(RuntimeError, match="aborting"):
        run_load(bq_live, tiny)

    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM fact_events WHERE is_active")[0]["n"] == 5
    assert bq_live.run_sql("SELECT name FROM fact_events WHERE event_id = 'fixture-evt-1'")[0]["name"] == \
        "Fixture Event 1"


def test_dimensions_and_dim_date_match_the_postgres_seed(bq_live):
    assert {r["event_type_name"]: r["event_type_id"]
            for r in bq_live.run_sql("SELECT * FROM dim_event_type")} == {"In-Person": 1, "Virtual": 2, "Hybrid": 3}
    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM dim_event_category")[0]["n"] == 7
    assert bq_live.run_sql("SELECT COUNT(*) AS n FROM dim_date")[0]["n"] == 3774
    # 2026-10-05 was a Monday: ISO day 1, not a weekend
    row = bq_live.run_sql("SELECT day_of_week, day_name, month_name, is_weekend FROM dim_date WHERE date_key = 20261005")[0]
    assert (row["day_of_week"], row["day_name"], row["month_name"], row["is_weekend"]) == (1, "Monday", "October", False)
