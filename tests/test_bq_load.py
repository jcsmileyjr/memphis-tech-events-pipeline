"""BigQuery loader: logic and safety checks that need no cloud and no google library.

A fake `bigquery` module and a fake client stand in for the real ones. What the SQL itself
does (MERGE, guard rollback, soft deletes) is proven against a real dataset by
tests/test_bq_load_live.py, which is skipped unless you opt in.
"""

import logging
import re
from pathlib import Path

import pytest

import bq_load
import load
from conftest import ROOT, SMALL_FIXTURE
from test_load import good_row


# --- fakes ----------------------------------------------------------------------

class _Record:
    def __init__(self, *args, **kwargs):
        self.args, self.kwargs = args, kwargs

    def __getattr__(self, name):
        try:
            return self.__dict__["kwargs"][name]
        except KeyError:
            raise AttributeError(name) from None


class FakeBQ:
    """The few names of google.cloud.bigquery that bq_load uses."""

    class SchemaField(_Record): pass
    class LoadJobConfig(_Record): pass
    class QueryJobConfig(_Record): pass
    class ScalarQueryParameter(_Record): pass
    class ArrayQueryParameter(_Record): pass


class FakeJob:
    def __init__(self, rows=None, error=None):
        self._rows, self._error = rows or [], error

    def result(self):
        if self._error:
            raise self._error
        return self._rows


class FakeClient:
    def __init__(self, result=None, error=None):
        self.loads = []     # (rows, destination, config)
        self.queries = []   # (sql, config)
        self._result = result or {"inserted": 5, "updated": 0, "deactivated": 0}
        self._error = error

    def load_table_from_json(self, rows, destination, job_config=None):
        self.loads.append((rows, destination, job_config))
        return FakeJob()

    def query(self, sql, job_config=None):
        self.queries.append((sql, job_config))
        return FakeJob(rows=[self._result], error=self._error)


SETTINGS = bq_load.Settings(project="demo-project", dataset="star_test", max_bytes_billed=50 * 1024 * 1024)


def make_loader(client=None):
    client = client or FakeClient()
    return bq_load.BigQueryLoader(SETTINGS, client, FakeBQ), client


def parsed(rows):
    events, present_ids = load.parse_events(rows, "test")
    return events, present_ids


def params_of(client) -> dict:
    """The query parameters of the load script, by name."""
    config = client.queries[-1][1]
    return {p.args[0]: p for p in config.query_parameters}


# --- what gets staged and passed -------------------------------------------------

def test_rejected_rows_stay_in_present_ids_but_are_not_staged():
    rows = [good_row(event_id="ok"), good_row(event_id="bad", name=None)]
    events, present_ids = parsed(rows)
    loader, client = make_loader()
    loader.load(events, present_ids, load.read_groups())

    staged_ids = {r["event_id"] for r in client.loads[1][0]}
    assert staged_ids == {"ok"}
    # the rejected row must not look "removed from the source"
    assert set(params_of(client)["present_ids"].args[2]) == {"ok", "bad"}


def test_blank_group_is_staged_as_the_catch_all_group():
    rows = [good_row(event_id="a", group_id=None), good_row(event_id="b", group_id=9)]
    events, present_ids = parsed(rows)
    loader, client = make_loader()
    loader.load(events, present_ids, load.read_groups())
    staged = {r["event_id"]: r["group_id"] for r in client.loads[1][0]}
    assert staged == {"a": load.CATCH_ALL_GROUP_ID, "b": 9}
    groups = {r["group_id"]: r for r in client.loads[0][0]}
    assert groups[load.CATCH_ALL_GROUP_ID]["is_catch_all"] is True
    assert sum(1 for g in groups.values() if g["is_catch_all"]) == 1


def test_blank_time_is_staged_as_null_not_a_placeholder():
    events, present_ids = parsed([good_row(event_id="a", time=None), good_row(event_id="b", time="18:00")])
    rows = {r["event_id"]: r for r in bq_load.event_rows(events)}
    assert rows["a"]["event_time"] is None
    assert rows["b"]["event_time"] == "18:00:00"


def test_staging_uses_replace_load_jobs_into_the_configured_dataset():
    events, present_ids = parsed([good_row()])
    loader, client = make_loader()
    loader.load(events, present_ids, load.read_groups())
    assert [dest for _, dest, _ in client.loads] == [
        "demo-project.star_test.load_stage_groups", "demo-project.star_test.load_stage_events"]
    assert all(cfg.write_disposition == "WRITE_TRUNCATE" for _, _, cfg in client.loads)


def test_guard_fraction_and_allowed_values_come_from_load_py():
    events, present_ids = parsed([good_row()])
    loader, client = make_loader()
    loader.load(events, present_ids, load.read_groups())
    params = params_of(client)
    assert params["min_fraction"].args[2] == load.MIN_SNAPSHOT_FRACTION == 0.5
    assert params["event_types"].args[2] == load.EVENT_TYPES
    assert params["event_categories"].args[2] == load.EVENT_CATEGORIES


def test_load_returns_the_counts_from_the_script():
    events, present_ids = parsed([good_row()])
    loader, _ = make_loader(FakeClient(result={"inserted": 3, "updated": 2, "deactivated": 1}))
    assert loader.load(events, present_ids, load.read_groups()) == (3, 2, 1)


# --- the guard ---------------------------------------------------------------------

def test_guard_failure_from_the_script_becomes_the_same_runtime_error():
    class Rejected(Exception):
        message = ("Snapshot has 2 event(s) but 5 are active in the warehouse (less than 50%); "
                   "aborting so a partial extract cannot deactivate them")

    events, present_ids = parsed([good_row()])
    loader, _ = make_loader(FakeClient(error=Rejected()))
    with pytest.raises(RuntimeError, match="aborting"):
        loader.load(events, present_ids, load.read_groups())


def test_other_errors_are_not_disguised_as_the_guard():
    events, present_ids = parsed([good_row()])
    loader, _ = make_loader(FakeClient(error=ValueError("quota exceeded")))
    with pytest.raises(ValueError, match="quota"):
        loader.load(events, present_ids, load.read_groups())


SCRIPT = (ROOT / "sql" / "bigquery" / "load_events.sql").read_text(encoding="utf-8")


def test_script_runs_in_one_transaction_in_load_py_order():
    """dimensions -> fact upsert -> guard (counted after the upsert) -> soft delete -> commit."""
    order = [
        "BEGIN TRANSACTION", "MERGE dim_group", "INSERT INTO dim_event_type", "INSERT INTO dim_date",
        "MERGE fact_events", "SET active_after", "aborting so a partial extract",
        "UPDATE fact_events SET is_active = FALSE", "COMMIT TRANSACTION",
    ]
    positions = [SCRIPT.index(marker) for marker in order]
    assert positions == sorted(positions), dict(zip(order, positions))


def test_script_rolls_back_before_raising_and_never_deletes_rows():
    assert SCRIPT.count("ROLLBACK TRANSACTION") == SCRIPT.count("RAISE USING")
    code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("--"))
    assert not re.search(r"\bDELETE\b", code, re.IGNORECASE)  # the comments mention "soft delete"
    assert "event_id NOT IN UNNEST(@present_ids)" in SCRIPT
    assert "is_active = TRUE" in SCRIPT  # a reappearing event comes back, like Postgres


def test_script_and_load_py_use_the_same_guard_wording():
    assert bq_load.GUARD_MARKER in SCRIPT
    assert bq_load.GUARD_MARKER in Path(load.__file__).read_text(encoding="utf-8")


# --- cost cap -----------------------------------------------------------------------

def test_every_query_job_carries_the_bytes_billed_cap(monkeypatch):
    events, present_ids = parsed([good_row()])
    loader, client = make_loader()
    loader.init()
    loader.load(events, present_ids, load.read_groups())
    assert len(client.queries) == 2
    for _, config in client.queries:
        assert config.maximum_bytes_billed == SETTINGS.max_bytes_billed
        assert config.default_dataset == "demo-project.star_test"


# --- settings and the command line ---------------------------------------------------

def test_settings_need_a_project_and_default_the_rest():
    with pytest.raises(bq_load.SettingsError, match="BQ_PROJECT"):
        bq_load.load_settings({})
    s = bq_load.load_settings({"BQ_PROJECT": " p "})
    assert (s.project, s.location, s.dataset) == ("p", "US", "star")
    assert s.max_bytes_billed == bq_load.DEFAULT_MAX_BYTES_BILLED


@pytest.mark.parametrize("cap", ["1000000", "abc", "10485759"])
def test_settings_refuse_a_cap_that_would_make_every_query_fail(cap):
    with pytest.raises(bq_load.SettingsError):
        bq_load.load_settings({"BQ_PROJECT": "p", "BQ_MAX_BYTES_BILLED": cap})


def test_default_cap_covers_the_load_script_minimum():
    """Found live: the script's statements share one cap, and it needs about 130 MiB even for 5 events."""
    assert bq_load.DEFAULT_MAX_BYTES_BILLED >= 150 * 1024 * 1024


def test_settings_accept_the_minimum_cap():
    s = bq_load.load_settings({"BQ_PROJECT": "p", "BQ_MAX_BYTES_BILLED": "10485760"})
    assert s.max_bytes_billed == 10485760


def test_dry_run_validates_without_a_client(monkeypatch, caplog):
    def no_cloud(*args, **kwargs):
        raise AssertionError("--dry-run must not touch BigQuery")

    monkeypatch.setattr(bq_load, "get_bigquery", no_cloud)
    monkeypatch.setattr(bq_load, "make_client", no_cloud)
    monkeypatch.setattr("sys.argv", ["bq_load.py", "--dry-run", "--file", str(SMALL_FIXTURE)])
    with caplog.at_level(logging.INFO, logger="bq_load"):
        bq_load.main()
    assert "Dry run: validation passed" in caplog.text


def test_missing_project_ends_the_run_with_one_clear_line(monkeypatch):
    monkeypatch.delenv("BQ_PROJECT", raising=False)
    monkeypatch.setattr(bq_load, "_load_env_file", lambda: None)  # never read the real .env
    monkeypatch.setattr(bq_load, "get_bigquery", lambda: pytest.fail("must stop before using BigQuery"))
    monkeypatch.setattr("sys.argv", ["bq_load.py", "--file", str(SMALL_FIXTURE)])
    with pytest.raises(SystemExit) as exc:
        bq_load.main()
    assert "BQ_PROJECT is not set" in str(exc.value)


def test_main_logs_the_line_run_summary_reads(monkeypatch, caplog):
    monkeypatch.setattr(bq_load, "load_settings", lambda: SETTINGS)
    monkeypatch.setattr(bq_load, "get_bigquery", lambda: FakeBQ)
    monkeypatch.setattr(bq_load, "make_client", lambda settings, bq=None: FakeClient(
        result={"inserted": 5, "updated": 0, "deactivated": 0}))
    monkeypatch.setattr("sys.argv", ["bq_load.py", "--file", str(SMALL_FIXTURE)])
    with caplog.at_level(logging.INFO, logger="bq_load"):
        bq_load.main()
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import run_summary

    assert run_summary.parse("", "", caplog.text)["result"] == (5, 0, 0)


def test_no_google_library_is_imported_by_the_module_itself():
    source = (ROOT / "bq_load.py").read_text(encoding="utf-8")
    top_level_imports = [l for l in source.splitlines() if l.startswith(("import ", "from "))]
    assert not any("google" in l for l in top_level_imports)
