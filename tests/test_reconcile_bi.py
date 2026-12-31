"""scripts/reconcile_bi.py: the comparison and safety logic, offline (no BigQuery, no database)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import reconcile_bi as rb  # noqa: E402

MART_MONTHS = [{"month": "2026-01", "event_count": 3}, {"month": "2026-02", "event_count": 2}]
MART_AI = [{"month": "2026-01", "ai_count": 1}, {"month": "2026-02", "ai_count": 0}]


def test_equal_numbers_have_no_mismatch():
    rows = rb.compare_numbers(5, MART_AI, MART_MONTHS, MART_AI)
    assert [row[0] for row in rows] == ["total events", "AI events 2026-01", "AI events 2026-02"]
    assert rb.mismatches(rows) == []


def test_a_difference_of_one_is_a_mismatch():
    api_ai = [{"month": "2026-01", "ai_count": 2}, {"month": "2026-02", "ai_count": 0}]
    rows = rb.compare_numbers(6, api_ai, MART_MONTHS, MART_AI)
    assert rb.mismatches(rows) == [("total events", 5, 6), ("AI events 2026-01", 1, 2)]
    assert "| total events | 5 | 6 | NO |" in rb.table(rows)


def test_a_month_missing_on_one_side_is_a_mismatch():
    rows = rb.compare_numbers(5, MART_AI[:1], MART_MONTHS, MART_AI)
    assert rb.mismatches(rows) == [("AI events 2026-02", 0, None)]


def test_recon_url_keeps_the_login_and_changes_only_the_database():
    url = rb.recon_url("postgresql://me:p%40ss@localhost:5432/memphis_kafka")
    assert url == "postgresql://me:p%40ss@localhost:5432/memphis_recon"


@pytest.mark.parametrize("url", [
    "",
    "postgresql://u:p@db.abc.supabase.co:5432/postgres",
    "postgresql://u:p@localhost:5432/x?host=db.abc.supabase.co",
])
def test_recon_url_refuses_anything_but_this_computer(url):
    with pytest.raises(SystemExit):
        rb.recon_url(url)


def test_compare_refuses_a_remote_api():
    with pytest.raises(SystemExit):
        rb.run_compare("2026-12-31", "https://example.com")


def test_events_that_differ_are_named():
    # The pipeline test image has no kafka_transport folder.
    pytest.importorskip("kafka_transport.compare")
    same, changed = ["a", "name"], ["b", "old name"]
    only_local, only_cloud = rb.only_on_one_side([same, changed], [same, ["b", "new name"], ["c", "extra"]])
    assert only_local == ["b"]
    assert only_cloud == ["b", "c"]
