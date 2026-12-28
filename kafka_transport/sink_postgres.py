"""Write a batch of events to LOCAL Postgres, upserting on event_id.

Reuses load.py's helpers, but not load.load() (it expects the whole file and would mark
everything else inactive) and not load.connect() (it reads DATABASE_URL, which is Supabase).
"""

import os
import re
from typing import Optional

import psycopg2

import load
from kafka_transport.settings import GROUPS_FILE, ROOT, SettingsError, check_local_postgres


class PostgresSink:
    def __init__(self, url: str, schema: Optional[str] = None):
        self.url = check_local_postgres(url)
        if schema and not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise SettingsError("KAFKA_PG_SCHEMA must be a plain lowercase name")
        self.schema = schema
        self.groups = load.read_groups(GROUPS_FILE)
        self._tables_ready = False

    @classmethod
    def from_env(cls) -> "PostgresSink":
        return cls(os.getenv("KAFKA_PG_URL", ""), os.getenv("KAFKA_PG_SCHEMA") or None)

    def connect(self):
        options = {"connect_timeout": 5}
        if self.schema:
            options["options"] = f"-c search_path={self.schema}"
        return psycopg2.connect(self.url, **options)

    def _create_tables(self, conn) -> None:
        conn.autocommit = True  # the script has its own BEGIN/COMMIT
        with conn.cursor() as cur:
            cur.execute((ROOT / load.CREATE_TABLES_SQL).read_text(encoding="utf-8"))
        conn.autocommit = False
        self._tables_ready = True

    def write(self, events: list[load.Event]) -> None:
        """One transaction. `events` must not repeat an event_id."""
        conn = self.connect()
        try:
            if not self._tables_ready:
                self._create_tables(conn)
            with conn, conn.cursor() as cur:
                load.upsert_groups(cur, self.groups)
                # create_tables.sql already seeded both lookups, so only read their ids.
                cur.execute("SELECT event_type_name, event_type_id FROM dim_event_type")
                type_ids = dict(cur.fetchall())
                cur.execute("SELECT event_category_name, event_category_id FROM dim_event_category")
                category_ids = dict(cur.fetchall())
                load.extend_dim_date(cur, events)
                load.upsert_events(cur, events, type_ids, category_ids)
        finally:
            conn.close()
