"""reconcile_marts.py -- compare the dbt marts built on BigQuery with the same marts built on Postgres.

Ticket B1, step 8. Both sides must have been built from the SAME events file, and read on the same day
(trending_groups and has_upcoming_events depend on today's date in Memphis time).

  Postgres side : a LOCAL throwaway database only (the script refuses any other host), schema analytics.
  BigQuery side : JSON files exported with `bq query --format=json` (one per object, named <object>.json).

    python scripts/reconcile_marts.py --bq-dir PATH [--pg-url URL] [--only mart_events_per_month ...]

--pg-url defaults to the RECON_PG_URL environment variable. Exit code 0 when every compared object matches
in values; 1 when any value, row or key differs. A pure ordering difference is printed as a warning and
does not fail the run (see ORDER_NOTE).

`bq` writes every value as text (numbers, booleans), so each column has a declared type and both sides
are converted to it before comparing.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PG_SCHEMA = "analytics"

# object -> (key columns, {column: type}, sort used when reading both sides)
SPECS: dict[str, dict[str, Any]] = {
    "stg_events": {
        "key": ["event_id"],
        "columns": {
            "event_id": "str", "event_name": "str", "event_date": "date", "event_time": "time",
            "is_active": "bool", "event_type": "str", "event_category": "str",
            "group_id": "int", "group_name": "str", "is_catch_all": "bool",
        },
        "order_by": "event_id",
    },
    "mart_events_per_month": {
        "key": ["month"],
        "columns": {"month": "str", "event_count": "int"},
        "order_by": "month",
    },
    "mart_category_type_distribution": {
        "key": ["event_category", "event_type"],
        "columns": {"event_category": "str", "event_type": "str", "event_count": "int"},
        "order_by": "event_category, event_type",
    },
    "mart_ai_events_per_month": {
        "key": ["month"],
        "columns": {
            "month": "str", "event_count": "int", "ai_count": "int", "ai_share": "float",
            "ai_keyword_only_count": "int", "has_upcoming_events": "bool",
        },
        "order_by": "month",
    },
    "mart_event_listing": {
        "key": ["event_id"],
        "columns": {
            "event_id": "str", "event_date": "date", "event_time": "time", "event_name": "str",
            "event_type": "str", "event_category": "str", "group_name": "str",
            "is_active": "bool", "is_ai": "bool",
        },
        "order_by": "event_id",
    },
    "mart_trending_groups": {
        "key": ["group_name"],
        "columns": {"group_name": "str", "event_count": "int"},
        "order_by": "event_count DESC, group_name",
        "ordered": True,
    },
}

ORDER_NOTE = (
    "Postgres sorts text with the database's locale and BigQuery sorts by code point, so groups that tie on "
    "event_count can come out in a different order. The values are still equal."
)


# ---------------------------------------------------------------------------
# Safety: only ever read a local throwaway database
# ---------------------------------------------------------------------------

def check_local_host(url: str) -> None:
    """Exit unless every host in the connection URL is local (same rule as tests/conftest.py)."""
    parsed = urlparse(url)
    hosts = {h for h in (parsed.hostname,) if h}
    query = parse_qs(parsed.query)
    for key in ("host", "hostaddr"):
        hosts.update(query.get(key, []))
    if not hosts:
        raise SystemExit("The Postgres URL has no host. Refusing to guess.")
    bad = {h for h in hosts if h.lower() not in LOCAL_HOSTS}
    if bad:
        raise SystemExit(f"Refusing to read from {sorted(bad)}: only localhost, 127.0.0.1 or ::1 are allowed.")


# ---------------------------------------------------------------------------
# Normalising values so the two engines can be compared
# ---------------------------------------------------------------------------

def normalize(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind == "str":
        return str(value)
    if kind == "int":
        return int(value)
    if kind == "float":
        return round(float(value), 4)
    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() == "true"
        return bool(value)
    if kind == "date":
        return str(value)[:10]
    if kind == "time":
        return str(value)[:8]
    raise ValueError(f"unknown column type {kind!r}")


def normalize_row(row: dict, columns: dict[str, str]) -> dict:
    missing = [c for c in columns if c not in row]
    if missing:
        raise KeyError(f"column(s) {missing} not found; the row has {sorted(row)}")
    return {c: normalize(row[c], kind) for c, kind in columns.items()}


# ---------------------------------------------------------------------------
# Comparing
# ---------------------------------------------------------------------------

@dataclass
class Result:
    name: str
    bq_rows: int
    pg_rows: int
    only_in_bq: list = field(default_factory=list)
    only_in_pg: list = field(default_factory=list)
    value_diffs: list = field(default_factory=list)      # (key, column, bq value, pg value)
    problems: list = field(default_factory=list)         # duplicate keys and the like
    order_differs: bool = False

    @property
    def ok(self) -> bool:
        return not (self.only_in_bq or self.only_in_pg or self.value_diffs or self.problems)


def _index(name: str, rows: list[dict], spec: dict, side: str, problems: list) -> tuple[dict, list]:
    indexed: dict = {}
    order = []
    for raw in rows:
        row = normalize_row(raw, spec["columns"])
        key = tuple(row[k] for k in spec["key"])
        if key in indexed:
            problems.append(f"{side}: duplicate key {key}")
            continue
        indexed[key] = row
        order.append(key)
    return indexed, order


def compare(name: str, bq_rows: list[dict], pg_rows: list[dict]) -> Result:
    spec = SPECS[name]
    result = Result(name=name, bq_rows=len(bq_rows), pg_rows=len(pg_rows))
    bq, bq_order = _index(name, bq_rows, spec, "BigQuery", result.problems)
    pg, pg_order = _index(name, pg_rows, spec, "Postgres", result.problems)

    result.only_in_bq = sorted(set(bq) - set(pg))
    result.only_in_pg = sorted(set(pg) - set(bq))
    for key in sorted(set(bq) & set(pg)):
        for column in spec["columns"]:
            if bq[key][column] != pg[key][column]:
                result.value_diffs.append((key, column, bq[key][column], pg[key][column]))
    if spec.get("ordered") and bq_order != pg_order:
        result.order_differs = True
    return result


# ---------------------------------------------------------------------------
# Reading the two sides
# ---------------------------------------------------------------------------

def read_bq_export(path: Path) -> list[dict]:
    """A `bq query --format=json` file. Tolerates a BOM (Windows PowerShell) and text before the JSON."""
    text = path.read_text(encoding="utf-8-sig")
    start = text.find("[")
    if start < 0:
        raise ValueError(f"{path} does not contain a JSON array")
    return json.loads(_fix_bq_escapes(text[start:]))


def _fix_bq_escapes(text: str) -> str:
    """bq writes characters outside the basic plane as \\U0001d475, which is not valid JSON (JSON has
    \\uXXXX and surrogate pairs only). Turn each one into the character itself. An escaped backslash
    (\\\\) is skipped so a literal "\\U0001..." in the data is not touched."""
    def replace(match: "re.Match[str]") -> str:
        return match.group(0) if match.group(1) is None else chr(int(match.group(1), 16))

    return re.sub(r"\\\\|\\U([0-9a-fA-F]{8})", replace, text)


def read_pg(url: str, name: str) -> list[dict]:
    check_local_host(url)
    import psycopg2
    from psycopg2.extras import RealDictCursor

    spec = SPECS[name]
    with psycopg2.connect(url) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f'SELECT * FROM "{PG_SCHEMA}"."{name}" ORDER BY {spec["order_by"]}')
        return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def report(result: Result, limit: int = 5) -> str:
    lines = []
    status = "PASS" if result.ok else "FAIL"
    lines.append(f"{status}  {result.name}: BigQuery {result.bq_rows} rows, Postgres {result.pg_rows} rows")
    for problem in result.problems:
        lines.append(f"      problem: {problem}")
    for key in result.only_in_bq[:limit]:
        lines.append(f"      only in BigQuery: {key}")
    for key in result.only_in_pg[:limit]:
        lines.append(f"      only in Postgres: {key}")
    for key, column, bq_value, pg_value in result.value_diffs[:limit]:
        lines.append(f"      {key} {column}: BigQuery={bq_value!r} Postgres={pg_value!r}")
    extra = len(result.value_diffs) - limit
    if extra > 0:
        lines.append(f"      ... and {extra} more value difference(s)")
    if result.order_differs:
        lines.append(f"      WARNING order differs (values equal). {ORDER_NOTE}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--bq-dir", required=True, type=Path, help="folder holding <object>.json exports from bq")
    parser.add_argument("--pg-url", default=os.getenv("RECON_PG_URL"), help="LOCAL throwaway Postgres URL (default: $RECON_PG_URL)")
    parser.add_argument("--only", nargs="+", choices=sorted(SPECS), help="compare only these objects")
    args = parser.parse_args(argv)

    if not args.pg_url:
        raise SystemExit("Give --pg-url or set RECON_PG_URL (a local throwaway database).")
    check_local_host(args.pg_url)

    names = args.only or list(SPECS)
    failed = False
    for name in names:
        path = args.bq_dir / f"{name}.json"
        if not path.exists():
            print(f"FAIL  {name}: export file {path} not found")
            failed = True
            continue
        result = compare(name, read_bq_export(path), read_pg(args.pg_url, name))
        print(report(result))
        failed = failed or not result.ok

    print("\nRESULT: " + ("MISMATCH, see above" if failed else "every compared object matches"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
