"""The dbt marts are a parallel implementation of the API's SQL. The API is canonical.

* Drift guard (no database): dbt's AI keyword list must equal api.db.AI_KEYWORD_PATTERN.
* Parity (marker `dbt`): after `dbt build`, each mart returns the same figures as the
  matching function in api/db.py. A mismatch is a bug in one of the two.
  Skipped unless TEST_DATABASE_URL is set and the marts schema exists. The CI dbt job
  (tests.yml) runs these after `dbt build` and fails if any is skipped.
"""

import os
import re
from pathlib import Path

import pytest

from api import db as api_db

DBT_PROJECT = Path(__file__).resolve().parent.parent / "dbt" / "dbt_project.yml"
MARTS_SCHEMA = os.getenv("DBT_MARTS_SCHEMA", "analytics")


def _dbt_var(name: str) -> str:
    text = DBT_PROJECT.read_text(encoding="utf-8")
    match = re.search(rf"^\s+{name}:\s*'(.*)'\s*$", text, re.MULTILINE)
    assert match, f"var {name} (single-quoted) not found in {DBT_PROJECT}"
    return match.group(1)


def test_dbt_ai_keyword_pattern_equals_the_api_pattern():
    assert _dbt_var("ai_keyword_pattern") == api_db.AI_KEYWORD_PATTERN


def test_dbt_ai_category_equals_the_api_category():
    text = DBT_PROJECT.read_text(encoding="utf-8")
    assert re.search(rf'^\s+ai_category:\s*"{api_db.AI_CATEGORY}"\s*$', text, re.MULTILINE)


def test_dbt_trending_window_equals_the_api_default():
    text = DBT_PROJECT.read_text(encoding="utf-8")
    assert re.search(r"^\s+trending_window_days:\s*90\s*$", text, re.MULTILINE)


# ---------------------------------------------------------------------------
# Parity against a database where `dbt build` has run
# ---------------------------------------------------------------------------

@pytest.fixture
def conn():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    from conftest import check_test_database_url

    check_test_database_url(url)
    import psycopg2

    connection = psycopg2.connect(url)
    connection.autocommit = True
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (MARTS_SCHEMA,))
        if cur.fetchone() is None:
            connection.close()
            pytest.skip(f"schema {MARTS_SCHEMA!r} not found: run `dbt build` first")
    yield connection
    connection.close()


def _mart(conn, name: str) -> list[dict]:
    from psycopg2.extras import RealDictCursor

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f'SELECT * FROM "{MARTS_SCHEMA}"."{name}"')
        return [dict(r) for r in cur.fetchall()]


@pytest.mark.dbt
def test_events_per_month_matches_the_api(conn):
    assert _mart(conn, "mart_events_per_month") == [dict(r) for r in api_db.events_per_month(conn)]


@pytest.mark.dbt
def test_ai_events_per_month_matches_the_api(conn):
    assert _mart(conn, "mart_ai_events_per_month") == [dict(r) for r in api_db.ai_events_per_month(conn)]


@pytest.mark.dbt
def test_category_distribution_matches_the_api(conn):
    mart = {}
    for row in _mart(conn, "mart_category_type_distribution"):
        mart[row["event_category"]] = mart.get(row["event_category"], 0) + row["event_count"]
    api = {r["event_category"]: r["event_count"] for r in api_db.events_per_category(conn)}
    assert mart == api


@pytest.mark.dbt
def test_trending_groups_matches_the_api_default_window(conn):
    api = api_db.trending_groups(conn, days=90, limit=50)["items"]
    mart = _mart(conn, "mart_trending_groups")[:50]
    assert mart == [dict(r) for r in api]
