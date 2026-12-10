"""Guards scripts/dbt_summary.py: the dbt part of the run summary.

Uses sample run_results.json files (tests/fixtures/dbt_run_results_*.json); no database,
no dbt, no network. The summary must never copy dbt's free-text messages, because a
connection error can contain a host or user name.
"""

import sys

from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import dbt_summary  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


def render(name):
    return dbt_summary.render(dbt_summary.load_results(FIXTURES / name))


def test_all_green_counts():
    text = render("dbt_run_results_pass.json")
    assert "5 built" in text and "0 errored" in text
    assert "4 passed" in text and "0 failed" in text
    assert "Failed" not in text and "did not produce" not in text


def test_one_failed_test_is_named_with_its_row_count():
    text = render("dbt_run_results_failed_test.json")
    assert "5 built" in text
    assert "3 passed" in text and "1 failed" in text
    assert "assert_no_row_load_py_would_reject" in text
    assert "2 row(s)" in text


def test_errored_model_is_named_and_skipped_tests_are_counted():
    text = render("dbt_run_results_errored_model.json")
    assert "4 built" in text and "1 errored" in text
    assert "mart_ai_events_per_month" in text
    assert "2 skipped" in text


def test_messages_are_never_copied_into_the_summary():
    text = render("dbt_run_results_errored_model.json")
    assert "permission denied" not in text and "Database Error" not in text


def test_missing_file_says_no_results(tmp_path):
    assert dbt_summary.load_results(tmp_path / "nope.json") is None
    assert "did not produce" in dbt_summary.render(None)


def test_malformed_file_says_no_results(tmp_path):
    bad = tmp_path / "run_results.json"
    bad.write_text("{not json", encoding="utf-8")
    assert dbt_summary.load_results(bad) is None
    bad.write_text('{"results": "oops"}', encoding="utf-8")
    assert dbt_summary.load_results(bad) is None


def test_cli_always_exits_zero_and_writes_the_output(tmp_path, capsys):
    out = tmp_path / "summary.md"
    code = dbt_summary.main(["--results", str(FIXTURES / "dbt_run_results_failed_test.json"), "--output", str(out)])
    assert code == 0  # the dbt build step is what fails the job, not the summary
    assert "1 failed" in out.read_text(encoding="utf-8")
    code = dbt_summary.main(["--results", str(tmp_path / "nope.json"), "--output", str(out)])
    assert code == 0 and "did not produce" in out.read_text(encoding="utf-8")
