"""The weekly summary of Memphis tech events (Ticket B4). Runs inside the Airflow task image.

    python orchestration/weekly_report.py --as-of 2026-12-31T19:38:55+00:00
    python orchestration/weekly_report.py --check-access     # the report key must not reach other buckets

"A week" is the last full Monday through Sunday before --as-of, in Memphis (America/Chicago) time.
The numbers come from the dbt mart mart_event_listing in BigQuery. The report holds counts and public
event facts only. If anything in it looks like an email address, the step FAILS and writes nothing.

One object per week, so running it again replaces the same file:
    <bucket>/weekly-summary/2026-12-21_to_2026-12-27.md

Settings: BQ_PROJECT, BQ_LOCATION, and the report's OWN bucket login (never the snapshot login):
    REPORT_S3_ACCESS_KEY_ID, REPORT_S3_SECRET_ACCESS_KEY, REPORT_S3_ENDPOINT_URL,
    REPORT_S3_BUCKET (default mtsn-reports), REPORT_S3_REGION (default us-east-1)
"""

import argparse
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import snapshots  # noqa: E402  (for its S3 client, which works with any S3-compatible server)

MEMPHIS = ZoneInfo("America/Chicago")
MART = "mart_event_listing"
MARTS_DATASET = "analytics_kafka"
DEFAULT_BUCKET = "mtsn-reports"
PREFIX = "weekly-summary"
MAX_BYTES_BILLED = 128 * 1024 * 1024

# name@place.tld, and the disguised forms "name [at] place [dot] tld" / "name (at) place.tld".
_PLAIN = r"[\w.%+-]+[@\uff20][\w-]+(?:\.[\w-]+)+"
_DISGUISED = (r"[\w.%+-]+\s*[\[({]\s*at\s*[\])}]\s*[\w-]+"
              r"(?:\s*(?:\.|[\[({]\s*dot\s*[\])}])\s*[\w-]+)+")
EMAIL = re.compile(f"{_PLAIN}|{_DISGUISED}", re.IGNORECASE)


class EmailFound(Exception):
    """The message names line numbers only, never the address: it ends up in logs."""


def week_for(as_of: datetime) -> tuple[date, date]:
    """(Monday, Sunday) of the last full week before `as_of`, by the date in Memphis."""
    if as_of.tzinfo is None:
        raise ValueError("--as-of needs a time zone, for example 2026-12-31T12:00:00-06:00")
    today = as_of.astimezone(MEMPHIS).date()
    monday = today - timedelta(days=today.weekday() + 7)
    return monday, monday + timedelta(days=6)


def object_key(monday: date, sunday: date) -> str:
    return f"{PREFIX}/{monday.isoformat()}_to_{sunday.isoformat()}.md"


def check_no_email(text: str) -> None:
    bad = [str(number) for number, line in enumerate(text.splitlines(), 1) if EMAIL.search(line)]
    if bad:
        raise EmailFound(f"The report has something that looks like an email address on line(s) "
                         f"{', '.join(bad)}. Nothing was written. Fix the event's name or group in Contentful.")


def _cell(value) -> str:
    """One Markdown table cell: no line breaks, and a | cannot start a new column."""
    return " ".join(str(value).split()).replace("|", "\\|")


def _time(value) -> str:
    """'18:00:00' -> '6:00 PM'. Blank and the 23:59 placeholder both mean the time is not known."""
    text = str(value or "")[:5]
    if not text or text == "23:59":
        return "Time not listed"
    return datetime.strptime(text, "%H:%M").strftime("%I:%M %p").lstrip("0")


def _counts(title: str, column: str, counts: Counter, limit: int | None = None) -> list[str]:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return [f"## {title}", "", f"| {column} | Events |", "|---|---|",
            *[f"| {_cell(name)} | {count} |" for name, count in ranked], ""]


def build_report(events: list[dict], monday: date, sunday: date) -> str:
    """Markdown for one week. `events` are rows of mart_event_listing inside that week."""
    events = sorted((e for e in events if e["is_active"]),
                    key=lambda e: (str(e["event_date"]), str(e["event_time"] or ""), e["event_name"], e["event_id"]))
    named = [e for e in events if e["group_name"]]
    coverage = (f"{len(named)} of {len(events)} events had a named group. "
                "Group numbers leave out the rest.")
    lines = [f"# Memphis tech events: {monday:%b} {monday.day} to {sunday:%b} {sunday.day}, {sunday.year}", "",
             f"- **Events:** {len(events)}",
             f"- **AI events:** {sum(bool(e['is_ai']) for e in events)}", ""]
    if not events:
        return "\n".join(lines + ["No events are listed for this week.", ""])

    lines += _counts("By category", "Category", Counter(e["event_category"] for e in events))
    lines += _counts("By type", "Type", Counter(e["event_type"] for e in events))
    if named:
        lines += _counts("Most active groups", "Group", Counter(e["group_name"] for e in named), limit=5)
    lines += [f"_{coverage}_", "", "## Events", "",
              "| Date | Time | Event | Category | Type | Group |", "|---|---|---|---|---|---|"]
    for e in events:
        day = date.fromisoformat(str(e["event_date"])[:10])
        cells = [f"{day:%a %b} {day.day}", _time(e["event_time"]), e["event_name"],
                 e["event_category"], e["event_type"], e["group_name"] or "Not listed"]
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    lines += ["", f"_{coverage}_", "",
              "_An AI event is in the AI category, or has an AI keyword as a whole word in its name._", ""]
    return "\n".join(lines)


def write_report(client, bucket: str, key: str, text: str) -> None:
    """The check comes first, so a report with an address never reaches the bucket."""
    check_no_email(text)
    client.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"),
                      ContentType="text/markdown; charset=utf-8")


def bucket_settings(environ: Mapping[str, str]) -> snapshots.Settings:
    """The report's own login. There is deliberately no fallback to the snapshot login."""
    names = ("REPORT_S3_ACCESS_KEY_ID", "REPORT_S3_SECRET_ACCESS_KEY", "REPORT_S3_ENDPOINT_URL")
    missing = [name for name in names if not environ.get(name)]
    if missing:
        raise SystemExit(f"Report settings are missing: {', '.join(missing)} (see .env.example).")
    return snapshots.Settings(
        bucket=environ.get("REPORT_S3_BUCKET") or DEFAULT_BUCKET,
        access_key_id=environ[names[0]],
        secret_access_key=environ[names[1]],
        endpoint_url=environ[names[2]],
        region=environ.get("REPORT_S3_REGION") or snapshots.DEFAULT_REGION,
    )


def read_week(monday: date, sunday: date) -> list[dict]:
    from google.cloud import bigquery

    project = os.environ["BQ_PROJECT"]
    client = bigquery.Client(project=project, location=os.environ.get("BQ_LOCATION") or "US")
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=MAX_BYTES_BILLED,
        query_parameters=[bigquery.ScalarQueryParameter("monday", "DATE", monday),
                          bigquery.ScalarQueryParameter("sunday", "DATE", sunday)])
    sql = (f"SELECT * FROM `{project}.{MARTS_DATASET}.{MART}` "
           "WHERE event_date BETWEEN @monday AND @sunday")
    return [dict(row.items()) for row in client.query(sql, job_config=config).result()]


def check_access(environ: Mapping[str, str], other_bucket: str = "mtsn-snapshots") -> int:
    """Try to use the report login on the snapshot bucket. Both tries should be refused."""
    from botocore.exceptions import ClientError

    client = snapshots.make_client(bucket_settings(environ))
    tries = {"list": lambda: client.list_objects_v2(Bucket=other_bucket, MaxKeys=1),
             "write": lambda: client.put_object(Bucket=other_bucket, Key="_report-access-check", Body=b"")}
    allowed = []
    for name, attempt in tries.items():
        try:
            attempt()
            allowed.append(name)
            print(f"{name} on {other_bucket}: ALLOWED (it should be refused)")
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            if code not in ("AccessDenied", "403"):
                raise
            print(f"{name} on {other_bucket}: refused, as it should be")
    return 1 if allowed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--as-of", help="a time with a zone; the report covers the last full week before it")
    what.add_argument("--check-access", action="store_true")
    args = parser.parse_args(argv)

    if args.check_access:
        # Run by hand on this computer: the key is in .env.airflow and the server is on localhost.
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent.parent / ".env.airflow")
        os.environ.setdefault("REPORT_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
        return check_access(os.environ)
    settings = bucket_settings(os.environ)   # fail before querying if the login is missing
    monday, sunday = week_for(datetime.fromisoformat(args.as_of))
    events = read_week(monday, sunday)
    text = build_report(events, monday, sunday)
    key = object_key(monday, sunday)
    try:
        write_report(snapshots.make_client(settings), settings.bucket, key, text)
    except EmailFound as exc:
        print(exc)
        return 1
    print(f"Wrote {settings.bucket}/{key}: {len(events)} event row(s) for {monday} to {sunday}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
