"""Write a batch of events to the BigQuery dataset made for this experiment (star_kafka).

Uses bq_load.py's client, table setup, staging load and per-job bytes cap. Staging uses batch
load jobs (free), not streaming. Credentials: Application Default Credentials, as for bq_load.py.
"""

import dataclasses
import os
from pathlib import Path

import bq_load
import load
from kafka_transport.settings import GROUPS_FILE, ROOT, SettingsError, check_dataset

MERGE_SQL = Path(__file__).with_name("merge_events.sql")
TABLES = ["fact_events", "dim_date", "dim_group", "dim_event_category", "dim_event_type",
          bq_load.STAGE_EVENTS, bq_load.STAGE_GROUPS]


class BigQuerySink:
    def __init__(self, loader: bq_load.BigQueryLoader):
        check_dataset(loader.settings.dataset)
        self.loader = loader
        self.groups = load.read_groups(GROUPS_FILE)
        self._tables_ready = False

    @classmethod
    def from_env(cls) -> "BigQuerySink":
        dataset = check_dataset(os.getenv("KAFKA_BQ_DATASET") or "star_kafka")
        try:
            base = bq_load.load_settings()
        except bq_load.SettingsError as exc:
            raise SettingsError(str(exc)) from None
        settings = dataclasses.replace(base, dataset=dataset)
        bq = bq_load.get_bigquery()
        return cls(bq_load.BigQueryLoader(settings, bq_load.make_client(settings, bq), bq))

    def query(self, sql: str, parameters: list | None = None) -> list:
        config = self.loader._query_config(parameters)
        return list(self.loader.client.query(sql, job_config=config).result())

    def init(self) -> None:
        # bq_load's SQL path is relative to the project root.
        self.query((ROOT / bq_load.CREATE_TABLES_SQL).read_text(encoding="utf-8"))
        self._tables_ready = True

    def write(self, events: list[load.Event]) -> None:
        """Stage, then merge in one transaction. `events` must not repeat an event_id."""
        if not self._tables_ready:
            self.init()
        self.loader._stage(bq_load.STAGE_GROUPS, bq_load.group_rows(self.groups), bq_load.GROUP_SCHEMA)
        self.loader._stage(bq_load.STAGE_EVENTS, bq_load.event_rows(events), bq_load.EVENT_SCHEMA)
        bq = self.loader.bq
        self.query(MERGE_SQL.read_text(encoding="utf-8"), [
            bq.ScalarQueryParameter("first_date", "DATE", min(e.event_date for e in events)),
            bq.ScalarQueryParameter("last_date", "DATE", max(e.event_date for e in events)),
        ])
