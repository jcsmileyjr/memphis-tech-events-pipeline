"""
bq_load.py -- load the newest cleaned events file into the BigQuery star schema (second warehouse).

Run by hand from the project root. It is NOT part of the Friday workflow.
    python bq_load.py                # load the newest data/clean/events_clean_*.json
    python bq_load.py --dry-run      # validate the file and report; no BigQuery connection
    python bq_load.py --init         # run sql/bigquery/create_tables.sql first, then load
    python bq_load.py --file PATH    # load a specific clean file
    python bq_load.py --snapshot KEY # load clean/KEY (e.g. 2026-12-12) from the snapshot bucket

Settings (environment or .env; see .env.example):
    BQ_PROJECT            GCP project id (required)
    BQ_LOCATION           default US
    BQ_DATASET            default star
    BQ_MAX_BYTES_BILLED   cap per query job, default 512 MiB. The load script is one job, so its statements
                          share the cap (BigQuery bills at least 10 MiB per table each statement reads)
Credentials: Application Default Credentials only (for this project, impersonating the loader service
account: gcloud auth application-default login --impersonate-service-account=...). No key file.

Validation is load.py's own code (load.parse_events, read_groups, check_groups_exist), so the same
rows are accepted and rejected. After that: the valid rows go into two staging tables with a load job,
then ONE transactional script (sql/bigquery/load_events.sql) does what load.load() does in Postgres:
dimensions -> fact MERGE on event_id -> half-size guard -> soft deletes. Re-running never duplicates.
"""

import argparse
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

import load  # validation and constants are shared with the Postgres loader; it imports only the stdlib

log = logging.getLogger("bq_load")

CREATE_TABLES_SQL = Path("sql/bigquery/create_tables.sql")
LOAD_EVENTS_SQL = Path("sql/bigquery/load_events.sql")

STAGE_EVENTS = "load_stage_events"
STAGE_GROUPS = "load_stage_groups"

DEFAULT_LOCATION = "US"
DEFAULT_DATASET = "star"
MIN_BYTES_BILLED = 10 * 1024 * 1024      # BigQuery bills at least 10 MiB per table a statement reads
# The cap on a script job is ONE budget shared by all its statements (observed live: the fact MERGE
# failed because earlier statements had already used up the allowance). load_events.sql runs about a
# dozen statements that read 1 to 4 tables each, so even for 5 events it bills roughly 130 MiB at minimum.
# 512 MiB leaves headroom and is still a tiny fraction of the free 1 TiB per month.
DEFAULT_MAX_BYTES_BILLED = 512 * 1024 * 1024

GUARD_MARKER = "aborting so a partial extract"


class SettingsError(Exception):
    """A setting is missing or unusable. The message is safe to print."""


@dataclass(frozen=True)
class Settings:
    project: str
    location: str = DEFAULT_LOCATION
    dataset: str = DEFAULT_DATASET
    max_bytes_billed: int = DEFAULT_MAX_BYTES_BILLED


# ---------------------------------------------------------------------------
# Settings and client
# ---------------------------------------------------------------------------

def _load_env_file() -> None:
    """Read .env into os.environ (load.py does the same). Tests replace this."""
    from dotenv import load_dotenv

    load_dotenv()


def _clean(value: Optional[str]) -> str:
    return (value or "").strip()


def load_settings(environ: Optional[Mapping[str, str]] = None) -> Settings:
    if environ is None:
        _load_env_file()
        environ = os.environ
    project = _clean(environ.get("BQ_PROJECT"))
    if not project:
        raise SettingsError("BQ_PROJECT is not set. Set it in the environment or in .env (see .env.example).")

    raw_cap = _clean(environ.get("BQ_MAX_BYTES_BILLED"))
    cap = DEFAULT_MAX_BYTES_BILLED
    if raw_cap:
        try:
            cap = int(raw_cap)
        except ValueError:
            raise SettingsError("BQ_MAX_BYTES_BILLED must be a whole number of bytes.") from None
        if cap < MIN_BYTES_BILLED:
            raise SettingsError(
                f"BQ_MAX_BYTES_BILLED={cap} is below {MIN_BYTES_BILLED} (10 MiB), the least BigQuery bills "
                "for a query that reads a table, so every query would fail."
            )
    return Settings(
        project=project,
        location=_clean(environ.get("BQ_LOCATION")) or DEFAULT_LOCATION,
        dataset=_clean(environ.get("BQ_DATASET")) or DEFAULT_DATASET,
        max_bytes_billed=cap,
    )


def get_bigquery():
    """The google.cloud.bigquery module, imported only when a real run needs it, so a missing
    library can never affect the rest of the pipeline or its tests."""
    from google.cloud import bigquery

    return bigquery


def make_client(settings: Settings, bq=None):
    """A BigQuery client using Application Default Credentials. No key file, nothing logged."""
    bq = bq or get_bigquery()
    return bq.Client(project=settings.project, location=settings.location)


# ---------------------------------------------------------------------------
# Rows for the staging tables
# ---------------------------------------------------------------------------

def event_rows(events: list[load.Event]) -> list[dict]:
    """Typed events as JSON-safe dicts for a load job. Blank stays None; nothing is invented."""
    return [
        {
            "event_id": e.event_id,
            "date_key": e.date_key,
            "event_date": e.event_date.isoformat(),
            "event_time": e.event_time.isoformat() if e.event_time else None,
            "event_type": e.event_type,
            "event_category": e.event_category,
            "group_id": e.group_id,
            "name": e.name,
            "description": e.description,
            "short_intro": e.short_intro,
            "created_at": e.created_at.isoformat(),
            "updated_at": e.updated_at.isoformat(),
        }
        for e in events
    ]


def group_rows(groups: list[dict]) -> list[dict]:
    return [
        {
            "group_id": g["id"],
            "group_name": g["name"],
            "group_description": g.get("description"),
            "is_catch_all": g["id"] == load.CATCH_ALL_GROUP_ID,
        }
        for g in groups
    ]


EVENT_SCHEMA = [
    ("event_id", "STRING"), ("date_key", "INT64"), ("event_date", "DATE"), ("event_time", "TIME"),
    ("event_type", "STRING"), ("event_category", "STRING"), ("group_id", "INT64"), ("name", "STRING"),
    ("description", "STRING"), ("short_intro", "STRING"), ("created_at", "TIMESTAMP"), ("updated_at", "TIMESTAMP"),
]
GROUP_SCHEMA = [
    ("group_id", "INT64"), ("group_name", "STRING"), ("group_description", "STRING"), ("is_catch_all", "BOOL"),
]


# ---------------------------------------------------------------------------
# BigQuery work
# ---------------------------------------------------------------------------

class BigQueryLoader:
    """Everything that talks to BigQuery. `client` and `bq` are injected so tests need neither."""

    def __init__(self, settings: Settings, client: Any, bq: Any):
        self.settings = settings
        self.client = client
        self.bq = bq

    def _table(self, name: str) -> str:
        return f"{self.settings.project}.{self.settings.dataset}.{name}"

    def _query_config(self, parameters: Optional[list] = None):
        # Every query job carries the bytes-billed cap and runs against the configured dataset.
        return self.bq.QueryJobConfig(
            default_dataset=f"{self.settings.project}.{self.settings.dataset}",
            maximum_bytes_billed=self.settings.max_bytes_billed,
            query_parameters=parameters or [],
        )

    def _stage(self, table: str, rows: list[dict], schema: list[tuple[str, str]]) -> None:
        """Replace a staging table with `rows` using a load job (batch load, not streaming)."""
        config = self.bq.LoadJobConfig(
            schema=[self.bq.SchemaField(name, kind) for name, kind in schema],
            write_disposition="WRITE_TRUNCATE",
        )
        self.client.load_table_from_json(rows, self._table(table), job_config=config).result()

    def init(self) -> None:
        """Create tables and static seeds from sql/bigquery/create_tables.sql (idempotent)."""
        self.client.query(CREATE_TABLES_SQL.read_text(encoding="utf-8"), job_config=self._query_config()).result()
        log.info("Ran %s in %s.%s", CREATE_TABLES_SQL, self.settings.project, self.settings.dataset)

    def load(self, events: list[load.Event], present_ids: set[str], groups: list[dict]) -> tuple[int, int, int]:
        """Stage the rows, then run the transactional script. Returns (inserted, updated, deactivated)."""
        self._stage(STAGE_GROUPS, group_rows(groups), GROUP_SCHEMA)
        self._stage(STAGE_EVENTS, event_rows(events), EVENT_SCHEMA)
        log.info("Staged %s event(s) and %s group(s)", len(events), len(groups))

        p = self.bq
        parameters = [
            p.ArrayQueryParameter("present_ids", "STRING", sorted(present_ids)),
            p.ScalarQueryParameter("min_fraction", "FLOAT64", load.MIN_SNAPSHOT_FRACTION),
            p.ArrayQueryParameter("event_types", "STRING", list(load.EVENT_TYPES)),
            p.ArrayQueryParameter("event_categories", "STRING", list(load.EVENT_CATEGORIES)),
            p.ScalarQueryParameter("first_date", "DATE", min(e.event_date for e in events)),
            p.ScalarQueryParameter("last_date", "DATE", max(e.event_date for e in events)),
        ]
        sql = LOAD_EVENTS_SQL.read_text(encoding="utf-8")
        try:
            rows = list(self.client.query(sql, job_config=self._query_config(parameters)).result())
        except Exception as exc:
            message = getattr(exc, "message", None) or str(exc)
            if GUARD_MARKER in message:
                # Same failure, same wording as load.deactivate_missing; the script already rolled back.
                raise RuntimeError(message) from None
            raise
        row = rows[0]
        return int(row["inserted"]), int(row["updated"]), int(row["deactivated"])


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="validate the file and report; do not connect")
    parser.add_argument("--init", action="store_true", help="run sql/bigquery/create_tables.sql before loading")
    parser.add_argument("--file", type=Path, help="clean JSON file to load (default: newest in data/clean)")
    parser.add_argument("--snapshot", metavar="KEY",
                        help="load the clean data of this snapshot (a date such as 2026-12-12) from the bucket "
                             "configured by the SNAPSHOT_S3_* settings, instead of from a local file")
    args = parser.parse_args()
    if args.snapshot and args.file:
        parser.error("--snapshot and --file cannot be used together")

    if args.snapshot:
        events, present_ids = load.load_from_snapshot_or_exit(args.snapshot)
    else:
        events, present_ids = load.read_events(args.file or load.latest_clean_file())
    if not events:
        sys.exit("No valid events to load.")
    groups = load.read_groups()
    load.check_groups_exist(events, groups)

    log.info("Date range %s to %s; %s event(s) in the catch-all group; %s without a time",
             min(e.event_date for e in events), max(e.event_date for e in events),
             sum(1 for e in events if e.group_id == load.CATCH_ALL_GROUP_ID),
             sum(1 for e in events if e.event_time is None))

    if args.dry_run:
        log.info("Dry run: validation passed, nothing written")
        return

    try:
        settings = load_settings()
    except SettingsError as exc:
        sys.exit(str(exc))
    bq = get_bigquery()
    loader = BigQueryLoader(settings, make_client(settings, bq), bq)
    if args.init:
        loader.init()
    inserted, updated, deactivated = loader.load(events, present_ids, groups)
    log.info("fact_events: %s inserted, %s updated, %s flagged is_active = false", inserted, updated, deactivated)


if __name__ == "__main__":
    main()
