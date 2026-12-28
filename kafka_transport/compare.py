"""Fingerprint the event table, to show that two loads produced identical tables.

    python -m kafka_transport.compare                      # local Postgres
    python -m kafka_transport.compare postgres bigquery    # both; exits 1 if they differ

Compared: every event column plus the type and category NAMES, sorted by event_id.
Left out: loaded_at, which records when the load ran.
"""

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, time, timezone

COLUMNS = ["event_id", "date_key", "event_date", "event_time", "event_type_name", "event_category_name",
           "group_id", "name", "description", "short_intro", "created_at", "updated_at", "is_active"]
QUERY = """
SELECT f.event_id, f.date_key, f.event_date, f.event_time, t.event_type_name, c.event_category_name,
       f.group_id, f.name, f.description, f.short_intro, f.created_at, f.updated_at, f.is_active
FROM fact_events AS f
JOIN dim_event_type AS t ON t.event_type_id = f.event_type_id
JOIN dim_event_category AS c ON c.event_category_id = f.event_category_id
"""


def _plain(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    return value


def fingerprint(rows) -> tuple[int, str]:
    """(row count, sha256) of rows given in COLUMNS order. Row order does not matter."""
    lines = sorted(json.dumps([_plain(v) for v in row], ensure_ascii=False) for row in rows)
    return len(lines), hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def postgres_rows(sink) -> list:
    conn = sink.connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(QUERY)
            return cur.fetchall()
    finally:
        conn.close()


def bigquery_rows(sink) -> list:
    return [[row[name] for name in COLUMNS] for row in sink.query(QUERY)]


def main() -> None:
    from kafka_transport.consume import SINKS, make_sink
    from kafka_transport.settings import SettingsError, load_env_file

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sinks", nargs="*", default=["postgres"], help=f"one or more of: {', '.join(SINKS)}")
    args = parser.parse_args()
    if set(args.sinks) - set(SINKS):
        parser.error(f"sinks must be from {SINKS}")

    load_env_file()
    results = []
    for name in args.sinks:
        try:
            sink = make_sink(name)
        except SettingsError as exc:
            sys.exit(str(exc))
        rows = postgres_rows(sink) if name == "postgres" else bigquery_rows(sink)
        count, digest = fingerprint(rows)
        results.append((count, digest))
        print(f"{name:9} rows={count} sha256={digest}")
    if len(set(results)) > 1:
        sys.exit("the tables differ")


if __name__ == "__main__":
    main()
