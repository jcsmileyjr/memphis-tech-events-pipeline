"""dbt on BigQuery (Ticket B1): offline checks. No cloud account and no database are used.

* The marts and tests keep engine-specific SQL inside dbt/macros/portable.sql, so one model builds
  on Supabase's Postgres and on BigQuery. These tests stop Postgres-only syntax creeping back in.
* Every macro that differs by engine has a BigQuery version.
* The BigQuery profile has a cost cap and no key file.
* If a dbt install with the BigQuery adapter exists (.venv-dbt), the project is compiled for BigQuery and
  the compiled SQL is checked. Without it that one test is skipped.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DBT_DIR = ROOT / "dbt"
MACROS = DBT_DIR / "macros" / "portable.sql"
PROFILES = DBT_DIR / "profiles.yml"
DBT_EXE = ROOT / ".venv-dbt" / "Scripts" / "dbt.exe"
DBT_EXE_POSIX = ROOT / ".venv-dbt" / "bin" / "dbt"

# Syntax that only Supabase's Postgres (or the throwaway CI Postgres) understands.
POSTGRES_ONLY = {
    "a :: cast": re.compile(r"::"),
    "~* regex match": re.compile(r"~\*"),
    "generate_series": re.compile(r"generate_series", re.I),
    "date_trunc('month', ...)": re.compile(r"date_trunc\s*\(\s*'", re.I),
    "to_char": re.compile(r"\bto_char\b", re.I),
    "bool_or": re.compile(r"\bbool_or\b", re.I),
    "count(...) filter": re.compile(r"\)\s*filter\s*\(", re.I),
    "now()": re.compile(r"\bnow\s*\(", re.I),
    "interval '1 month'": re.compile(r"interval\s+'", re.I),
    r"\m or \M word boundary": re.compile(r"\\[mM]"),
}


def _sql_without_comments(path: Path) -> str:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        lines.append(line.split("--", 1)[0])
    return "\n".join(lines)


def _model_and_test_files() -> list[Path]:
    files = sorted((DBT_DIR / "models").rglob("*.sql")) + sorted((DBT_DIR / "tests").rglob("*.sql"))
    assert files, "no dbt model or test files found"
    return files


@pytest.mark.parametrize("path", _model_and_test_files(), ids=lambda p: str(p.relative_to(DBT_DIR)))
def test_models_and_tests_use_macros_not_postgres_only_syntax(path):
    sql = _sql_without_comments(path)
    # Jinja calls such as {{ as_int('count(*)') }} are fine; look at what is left outside them.
    sql = re.sub(r"\{\{.*?\}\}", " ", sql, flags=re.S)
    found = [label for label, pattern in POSTGRES_ONLY.items() if pattern.search(sql)]
    assert not found, f"{path.name} uses Postgres-only syntax {found}; move it into dbt/macros/portable.sql"


def test_every_macro_with_a_default_version_has_a_bigquery_version():
    text = MACROS.read_text(encoding="utf-8")
    defaults = set(re.findall(r"macro\s+default__(\w+)\(", text))
    bigquery = set(re.findall(r"macro\s+bigquery__(\w+)\(", text))
    assert defaults, "no default__ macros found"
    assert defaults == bigquery, f"missing a BigQuery version for {sorted(defaults - bigquery)}"


def test_default_versions_keep_the_postgres_sql_the_project_always_used():
    text = MACROS.read_text(encoding="utf-8")
    for fragment in (
        "date_trunc('month', {{ x }})::date",
        "generate_series(first_month, last_month, interval '1 month')::date",
        "to_char({{ x }}, 'YYYY-MM')",
        "(count({{ expr }}) filter (where {{ cond }}))",
        "bool_or({{ cond }})",
        "(now() at time zone '{{ tz }}')::date",
        "{{ col }} ~* '{{ pattern }}'",
    ):
        assert fragment in text, f"the Postgres version changed: {fragment}"


def _bigquery_profile_block() -> str:
    text = PROFILES.read_text(encoding="utf-8")
    match = re.search(r"^    bigquery:\n((?:      .*\n|\s*\n|    #.*\n)+)", text, re.MULTILINE)
    assert match, "no bigquery output in dbt/profiles.yml"
    return match.group(1)


def test_bigquery_profile_uses_impersonation_and_has_a_cost_cap_and_no_key():
    block = _bigquery_profile_block()
    assert re.search(r"^\s+type:\s*bigquery\s*$", block, re.MULTILINE)
    assert re.search(r"^\s+method:\s*oauth\s*$", block, re.MULTILINE)
    assert "impersonate_service_account" in block
    cap = re.search(
        r"^\s+maximum_bytes_billed:\s*\"\{\{\s*env_var\('DBT_BQ_MAX_BYTES_BILLED',\s*'(\d+)'\)\s*\|\s*as_number\s*\}\}\"\s*$",
        block,
        re.MULTILINE,
    )
    assert cap, "the BigQuery profile must cap bytes billed, from DBT_BQ_MAX_BYTES_BILLED with a default"
    default = int(cap.group(1))
    assert default >= 10 * 1024 * 1024, "BigQuery bills at least 10 MiB per table, a lower cap cannot run"
    assert default >= 4 * 10 * 1024 * 1024, "the biggest dbt query reads 4 tables (about 40 MiB): keep headroom"
    assert default <= 512 * 1024 * 1024, "a cap this high is no longer a seatbelt"
    for forbidden in ("keyfile", "private_key", "service-account-json", "method: service-account"):
        assert forbidden not in block, f"the profile must not use a key: found {forbidden}"


def test_both_cost_caps_are_documented_in_env_example():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in ("BQ_MAX_BYTES_BILLED", "DBT_BQ_MAX_BYTES_BILLED"):
        assert re.search(rf"^{name}=\s*$", text, re.MULTILINE), f"{name}= is missing from .env.example"


def test_the_cost_report_query_exists_and_reads_job_history():
    sql = (ROOT / "sql" / "bigquery" / "cost_report.sql").read_text(encoding="utf-8")
    assert "INFORMATION_SCHEMA.JOBS_BY_PROJECT" in sql and "total_bytes_billed" in sql


def test_default_target_is_still_ci():
    assert re.search(r"^\s+target:\s*ci\s*$", PROFILES.read_text(encoding="utf-8"), re.MULTILINE)


def test_bigquery_requirements_are_separate_from_the_ci_requirements():
    assert "bigquery" not in (ROOT / "requirements-dbt.txt").read_text(encoding="utf-8").lower()
    assert "dbt-bigquery" in (ROOT / "requirements-dbt-bigquery.txt").read_text(encoding="utf-8")


def _dbt_exe() -> Path | None:
    for candidate in (DBT_EXE, DBT_EXE_POSIX):
        if candidate.exists():
            return candidate
    return None


@pytest.mark.skipif(_dbt_exe() is None, reason="needs .venv-dbt (pip install -r requirements-dbt-bigquery.txt)")
def test_compiled_bigquery_sql_has_no_postgres_syntax_and_translates_the_regex(tmp_path):
    env = dict(
        os.environ,
        BQ_PROJECT="dummy-project",
        DBT_BQ_SERVICE_ACCOUNT="dummy@dummy.iam.gserviceaccount.com",
        DBT_SOURCE_SCHEMA="star",
    )
    result = subprocess.run(
        [str(_dbt_exe()), "compile", "--target", "bigquery", "--no-populate-cache",
         "--target-path", str(tmp_path / "target"), "--log-path", str(tmp_path / "logs")],
        cwd=DBT_DIR, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]

    compiled = tmp_path / "target" / "compiled" / "memphis_events"
    ai = (compiled / "models" / "marts" / "mart_ai_events_per_month.sql").read_text(encoding="utf-8")
    assert "REGEXP_CONTAINS(e.event_name, r'(?i)\\b(ai|llms?|gpt" in ai
    assert ai.count("\\b(") == 2 and ai.count(")\\b'") == 2
    for path in compiled.rglob("*.sql"):
        text = _sql_without_comments(path)
        found = [label for label, pattern in POSTGRES_ONLY.items() if pattern.search(text)]
        assert not found, f"{path.name} compiled for BigQuery still has Postgres-only syntax {found}"
