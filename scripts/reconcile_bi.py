"""reconcile_bi.py -- do the BI numbers (BigQuery marts) equal the dashboard's numbers? (Ticket B4)

Both sides must hold the same snapshot (one day's saved data file). From the project root:

    python scripts/reconcile_bi.py prepare --key 2026-12-31   # new LOCAL database memphis_recon, loaded from it
    python scripts/reconcile_bi.py serve                      # the API, reading memphis_recon (leave running)
    python scripts/reconcile_bi.py compare --key 2026-12-31   # in a second terminal

The dashboard reads that API, so what compare reads is what the dashboard shows.

Compared, with no difference allowed:
  * total events: sum of mart_events_per_month  vs  GET /events
  * AI events for each month: mart_ai_events_per_month  vs  GET /stats/ai-events-per-month
It first checks that memphis_recon and BigQuery's star_kafka hold exactly the same events.

The local login is taken from KAFKA_PG_URL in .env, so no password is typed or printed, and
DATABASE_URL (Supabase) is never used. BigQuery is read with the dbt sign-in file.
Exit code 0 only if everything matches.
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from dotenv import dotenv_values, load_dotenv  # noqa: E402

from reconcile_marts import check_local_host  # noqa: E402

RECON_DB = "memphis_recon"   # the only database this script creates or drops
MARTS_DATASET = "analytics_kafka"
STAR_DATASET = "star_kafka"
DEFAULT_API = "http://127.0.0.1:8000"
DBT_SIGN_IN = Path.home() / ".mtsn-gcp" / "dbt" / "adc.json"


def recon_url(local_url: str) -> str:
    """The same local server and login as `local_url`, but the memphis_recon database."""
    if not local_url:
        raise SystemExit("KAFKA_PG_URL is not set in .env.")
    check_local_host(local_url)
    return urlparse(local_url)._replace(path=f"/{RECON_DB}").geturl()


def _local_url() -> str:
    return (os.getenv("KAFKA_PG_URL") or dotenv_values(ROOT / ".env").get("KAFKA_PG_URL") or "").strip()


# ---------------------------------------------------------------------------
# The comparisons (no database, no network)
# ---------------------------------------------------------------------------

def compare_numbers(api_total: int, api_ai: list[dict], mart_months: list[dict], mart_ai: list[dict]) -> list[tuple]:
    """Rows of (what, mart value, dashboard value). A month missing on one side shows as None."""
    rows = [("total events", sum(int(r["event_count"]) for r in mart_months), int(api_total))]
    mart = {r["month"]: int(r["ai_count"]) for r in mart_ai}
    api = {r["month"]: int(r["ai_count"]) for r in api_ai}
    rows += [(f"AI events {month}", mart.get(month), api.get(month)) for month in sorted(set(mart) | set(api))]
    return rows


def mismatches(rows: list[tuple]) -> list[tuple]:
    return [row for row in rows if row[1] != row[2]]


def only_on_one_side(local_rows: list, bigquery_rows: list) -> tuple[list, list]:
    """(event ids only or different locally, event ids only or different in BigQuery).

    Each row is a sequence whose first value is the event id (kafka_transport.compare.COLUMNS).
    """
    from kafka_transport.compare import _plain

    def lines(rows):
        return {json.dumps([_plain(v) for v in row], ensure_ascii=False): row[0] for row in rows}

    local, cloud = lines(local_rows), lines(bigquery_rows)
    return (sorted(local[k] for k in set(local) - set(cloud)),
            sorted(cloud[k] for k in set(cloud) - set(local)))


def table(rows: list[tuple]) -> str:
    """A Markdown table, ready to paste into the docs."""
    out = ["| Number | BigQuery mart | Dashboard | Match |", "|---|---|---|---|"]
    out += [f"| {what} | {mart} | {dash} | {'yes' if mart == dash else 'NO'} |" for what, mart, dash in rows]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# prepare and serve
# ---------------------------------------------------------------------------

def prepare(key: str, replace: bool) -> int:
    import psycopg2

    local = _local_url()
    target = recon_url(local)
    conn = psycopg2.connect(local, connect_timeout=5)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (RECON_DB,))
            if cur.fetchone():
                if not replace:
                    raise SystemExit(f"{RECON_DB} already exists. Add --replace to delete it and load it again.")
                cur.execute(f"DROP DATABASE {RECON_DB}")
            cur.execute(f"CREATE DATABASE {RECON_DB}")
    finally:
        conn.close()
    print(f"Created local database {RECON_DB}; loading snapshot clean/{key}")
    # DATABASE_URL set here wins over .env: load_dotenv never replaces a value that is already set.
    return subprocess.run([sys.executable, "load.py", "--init", "--snapshot", key],
                          cwd=ROOT, env={**os.environ, "DATABASE_URL": target}).returncode


def serve(port: int) -> None:
    import uvicorn

    url = urlparse(recon_url(_local_url()))
    os.environ.update({
        "API_DB_HOST": url.hostname, "API_DB_PORT": str(url.port or 5432), "API_DB_NAME": RECON_DB,
        "API_DB_USER": unquote(url.username or ""), "API_DB_PASSWORD": unquote(url.password or ""),
    })
    print(f"API reading the LOCAL database {RECON_DB}. Press Ctrl+C to stop.")
    uvicorn.run("api.main:app", host="127.0.0.1", port=port)


# ---------------------------------------------------------------------------
# compare
# ---------------------------------------------------------------------------

def _get(api: str, path: str):
    with urllib.request.urlopen(f"{api}{path}", timeout=15) as response:
        return json.load(response)


def run_compare(key: str, api: str) -> int:
    check_local_host(api)
    target = recon_url(_local_url())
    if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") and DBT_SIGN_IN.is_file():
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(DBT_SIGN_IN)
    os.environ["KAFKA_BQ_DATASET"] = STAR_DATASET
    load_dotenv(ROOT / ".env")   # BQ_PROJECT; does not replace anything set above

    from kafka_transport import compare
    from kafka_transport.sink_bigquery import BigQuerySink
    from kafka_transport.sink_postgres import PostgresSink

    bigquery = BigQuerySink.from_env()
    local = compare.postgres_rows(PostgresSink(target))
    cloud = compare.bigquery_rows(bigquery)
    print(f"Reconciliation run {date.today().isoformat()}, snapshot {key}\n")
    for name, rows in (("memphis_recon", local), ("star_kafka", cloud)):
        count, digest = compare.fingerprint(rows)
        print(f"events in {name:13} rows={count} sha256={digest}")
    only_local, only_cloud = only_on_one_side(local, cloud)
    for label, ids in (("memphis_recon", only_local), ("star_kafka", only_cloud)):
        if ids:
            print(f"{len(ids)} event(s) only or different in {label}: {', '.join(ids[:10])}")

    project = bigquery.loader.settings.project

    def mart(name: str) -> list[dict]:
        return [dict(row.items()) for row in
                bigquery.query(f"SELECT * FROM `{project}.{MARTS_DATASET}.{name}` ORDER BY month")]

    api_total = _get(api, "/events?page=1")["total"]
    if api_total != len(local):
        raise SystemExit(f"STOP: the API reports {api_total} events but {RECON_DB} holds {len(local)}. "
                         "It is reading a different database. Stop it and use the serve command.")
    rows = compare_numbers(api_total, _get(api, "/stats/ai-events-per-month"),
                           mart("mart_events_per_month"), mart("mart_ai_events_per_month"))
    print()
    print(table(rows))

    bad = mismatches(rows)
    if only_local or only_cloud:
        print("\nRESULT: FAIL. The two sides do not hold the same events.")
        return 1
    if bad:
        print(f"\nRESULT: FAIL. {len(bad)} number(s) differ.")
        return 1
    print(f"\nRESULT: PASS. All {len(rows)} numbers match exactly.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="step", required=True)
    step = sub.add_parser("prepare")
    step.add_argument("--key", required=True, help="snapshot date, for example 2026-12-31")
    step.add_argument("--replace", action="store_true", help=f"delete an existing {RECON_DB} first")
    sub.add_parser("serve").add_argument("--port", type=int, default=8000)
    step = sub.add_parser("compare")
    step.add_argument("--key", required=True, help="the snapshot both sides were loaded from (for the record)")
    step.add_argument("--api-url", default=DEFAULT_API)
    args = parser.parse_args(argv)

    if args.step == "prepare":
        return prepare(args.key, args.replace)
    if args.step == "serve":
        serve(args.port)
        return 0
    return run_compare(args.key, args.api_url)


if __name__ == "__main__":
    sys.exit(main())
