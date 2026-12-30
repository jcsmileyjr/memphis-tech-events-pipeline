"""Where a run writes (Ticket B3). Standard library only, so it can be tested without Airflow.

A normal run writes to the live local stores. A backfill (a run started with a snapshot key)
writes to a separate copy, so older data can never overwrite newer data or mark it deleted.
The copy's names are fixed here; nothing the person types becomes a table or dataset name.
"""

import hashlib
from typing import NamedTuple


class Targets(NamedTuple):
    topic: str
    rejected_topic: str
    pg_schema: str      # "" means the database's normal schema
    bq_dataset: str


LIVE = Targets("events_airflow", "events_airflow.rejected", "", "star_kafka")
BACKFILL_SCHEMA = "backfill"
BACKFILL_DATASET = "star_kafka_backfill"


def targets(snapshot: str, run_id: str) -> Targets:
    """`snapshot` is the key a backfill was started with; "" for a normal run."""
    if not snapshot:
        return LIVE
    # A new topic for each backfill, so the consumers never replay an earlier one. A hash,
    # because run ids contain characters that topic names cannot.
    topic = f"events_airflow_backfill_{hashlib.sha256(run_id.encode()).hexdigest()[:10]}"
    return Targets(topic, f"{topic}.rejected", BACKFILL_SCHEMA, BACKFILL_DATASET)
