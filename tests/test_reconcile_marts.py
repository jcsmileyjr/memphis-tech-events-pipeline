"""scripts/reconcile_marts.py: the comparison logic, offline (no BigQuery, no database)."""

import datetime
import decimal
import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import reconcile_marts as rm  # noqa: E402


# ---------------------------------------------------------------------------
# Normalising: bq gives text, Postgres gives Python types
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bq_value, pg_value, kind",
    [
        ("12", 12, "int"),
        ("12", decimal.Decimal("12"), "int"),
        ("0.3", 0.3, "float"),
        ("0.3333", decimal.Decimal("0.3333"), "float"),
        ("true", True, "bool"),
        ("false", False, "bool"),
        ("2026-12-05", datetime.date(2026, 12, 5), "date"),
        ("10:30:00", datetime.time(10, 30), "time"),
        ("2026-12", "2026-12", "str"),
        (None, None, "int"),
    ],
)
def test_the_two_engines_normalise_to_the_same_value(bq_value, pg_value, kind):
    assert rm.normalize(bq_value, kind) == rm.normalize(pg_value, kind)


def test_a_name_that_looks_like_a_number_stays_text():
    assert rm.normalize("2026", "str") == "2026"
    assert rm.normalize("2026", "str") != rm.normalize("2027", "str")


def test_unknown_column_type_is_an_error():
    with pytest.raises(ValueError):
        rm.normalize("x", "blob")


def test_a_missing_column_is_reported_not_ignored():
    with pytest.raises(KeyError):
        rm.normalize_row({"month": "2026-01"}, rm.SPECS["mart_events_per_month"]["columns"])


# ---------------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------------

def _months(*pairs, as_text=False):
    rows = [{"month": m, "event_count": str(c) if as_text else c} for m, c in pairs]
    return rows


def test_equal_marts_match_even_though_one_side_is_text():
    bq = _months(("2026-01", 3), ("2026-02", 0), as_text=True)
    pg = _months(("2026-01", 3), ("2026-02", 0))
    result = rm.compare("mart_events_per_month", bq, pg)
    assert result.ok and result.bq_rows == result.pg_rows == 2


def test_a_value_difference_names_the_key_column_and_both_values():
    result = rm.compare("mart_events_per_month", _months(("2026-01", 3)), _months(("2026-01", 4)))
    assert not result.ok
    assert result.value_diffs == [(("2026-01",), "event_count", 3, 4)]
    assert "BigQuery=3 Postgres=4" in rm.report(result)


def test_rows_on_only_one_side_are_reported_each_way():
    result = rm.compare("mart_events_per_month", _months(("2026-01", 1), ("2026-02", 1)), _months(("2026-01", 1), ("2026-03", 1)))
    assert result.only_in_bq == [("2026-02",)]
    assert result.only_in_pg == [("2026-03",)]
    assert not result.ok


def test_a_duplicate_key_is_a_failure_not_silently_collapsed():
    result = rm.compare("mart_events_per_month", _months(("2026-01", 1), ("2026-01", 1)), _months(("2026-01", 1)))
    assert not result.ok
    assert any("duplicate key" in p for p in result.problems)


def test_composite_keys_work_for_the_category_by_type_mart():
    row = {"event_category": "AI", "event_type": "Virtual", "event_count": "2"}
    same = rm.compare("mart_category_type_distribution", [row], [dict(row, event_count=2)])
    assert same.ok
    other = rm.compare("mart_category_type_distribution", [row], [dict(row, event_type="Hybrid", event_count=2)])
    assert other.only_in_bq == [("AI", "Virtual")] and other.only_in_pg == [("AI", "Hybrid")]


def test_ai_share_booleans_and_nulls_compare_correctly():
    bq = [{"month": "2026-01", "event_count": "10", "ai_count": "3", "ai_share": "0.3",
           "ai_keyword_only_count": "1", "has_upcoming_events": "true"}]
    pg = [{"month": "2026-01", "event_count": 10, "ai_count": 3, "ai_share": 0.3,
           "ai_keyword_only_count": 1, "has_upcoming_events": True}]
    assert rm.compare("mart_ai_events_per_month", bq, pg).ok
    pg[0]["ai_share"] = 0.3001
    assert not rm.compare("mart_ai_events_per_month", bq, pg).ok
    # a month with no events has a NULL share on both sides
    bq[0].update(event_count="0", ai_count="0", ai_share=None)
    pg[0].update(event_count=0, ai_count=0, ai_share=None, ai_keyword_only_count=1)
    assert rm.compare("mart_ai_events_per_month", bq, pg).ok


def test_a_tie_order_difference_is_a_warning_not_a_value_failure():
    bq = [{"group_name": "alpha", "event_count": "2"}, {"group_name": "Beta", "event_count": "2"}]
    pg = [{"group_name": "Beta", "event_count": 2}, {"group_name": "alpha", "event_count": 2}]
    result = rm.compare("mart_trending_groups", bq, pg)
    assert result.ok and result.order_differs
    assert "WARNING order differs" in rm.report(result)


def test_the_other_marts_do_not_report_order():
    bq = _months(("2026-01", 1), ("2026-02", 1))
    pg = _months(("2026-02", 1), ("2026-01", 1))
    assert not rm.compare("mart_events_per_month", bq, pg).order_differs


# ---------------------------------------------------------------------------
# Reading files and the local-only guard
# ---------------------------------------------------------------------------

def test_a_bq_export_with_a_bom_and_text_before_the_json_is_read(tmp_path):
    path = tmp_path / "x.json"
    path.write_bytes(b'\xef\xbb\xbfWaiting on job ... DONE\n[{"month":"2026-01","event_count":"3"}]')
    assert rm.read_bq_export(path) == [{"month": "2026-01", "event_count": "3"}]


def test_bq_escapes_for_characters_outside_the_basic_plane_are_read(tmp_path):
    # bq wrote \U0001d475 (not valid JSON) for a mathematical italic letter found in a real event name.
    path = tmp_path / "x.json"
    path.write_text('[{"event_name":"Design: \\U0001d475\\U0001d48a x \\u00e9 \\"q\\""}]', encoding="utf-8")
    assert rm.read_bq_export(path) == [{"event_name": 'Design: \U0001d475\U0001d48a x \u00e9 "q"'}]


def test_an_escaped_backslash_before_U_is_left_alone(tmp_path):
    path = tmp_path / "x.json"
    path.write_text('[{"event_name":"C:\\\\U0001d475"}]', encoding="utf-8")
    assert rm.read_bq_export(path) == [{"event_name": "C:\\U0001d475"}]


def test_a_file_without_json_is_an_error(tmp_path):
    path = tmp_path / "x.json"
    path.write_text("nothing here", encoding="utf-8")
    with pytest.raises(ValueError):
        rm.read_bq_export(path)


@pytest.mark.parametrize(
    "url",
    ["postgresql://u:p@127.0.0.1:55432/db", "postgresql://u:p@localhost/db", "postgresql://u:p@[::1]:5432/db"],
)
def test_local_hosts_are_allowed(url):
    rm.check_local_host(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@db.abcdefgh.supabase.co:5432/postgres",
        "postgresql://u:p@aws-0-us-east-1.pooler.supabase.com:6543/postgres",
        "postgresql://u:p@127.0.0.1/db?host=db.example.com",
        "postgresql://u:p@/db",
    ],
)
def test_any_non_local_or_missing_host_is_refused(url):
    with pytest.raises(SystemExit):
        rm.check_local_host(url)


def test_main_refuses_a_remote_database_before_reading_anything(tmp_path):
    with pytest.raises(SystemExit):
        rm.main(["--bq-dir", str(tmp_path), "--pg-url", "postgresql://u:p@db.x.supabase.co/postgres"])


def test_main_needs_a_pg_url(tmp_path, monkeypatch):
    monkeypatch.delenv("RECON_PG_URL", raising=False)
    with pytest.raises(SystemExit):
        rm.main(["--bq-dir", str(tmp_path)])


def test_every_spec_key_and_order_column_is_a_declared_column():
    for name, spec in rm.SPECS.items():
        assert set(spec["key"]) <= set(spec["columns"]), name
        first_sort_column = spec["order_by"].split(",")[0].split()[0]
        assert first_sort_column in spec["columns"], name
