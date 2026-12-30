"""Settings for the Kafka transport, with the safety checks that keep it away from real data.

Everything is read from the environment (and .env, which never overrides the environment).
DATABASE_URL is deliberately NEVER read here: in this project it points at Supabase's Postgres.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
GROUPS_FILE = ROOT / "data" / "reference" / "groups.json"

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# This computer, as seen from inside a Docker container (Ticket B3, Airflow tasks). Accepted only
# when KAFKA_PG_IN_DOCKER=1.
DOCKER_HOST_NAME = "host.docker.internal"
DATASET_PREFIX = "star_kafka"
SCHEMA_VERSION = "1"


class SettingsError(Exception):
    """A setting is missing or unsafe. The message is safe to print (no passwords)."""


@dataclass(frozen=True)
class Settings:
    bootstrap: str = "127.0.0.1:19092"
    topic: str = "events"
    rejected_topic: str = "events.rejected"


def load_env_file() -> None:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")


def load_settings(environ: Optional[Mapping[str, str]] = None) -> Settings:
    if environ is None:
        load_env_file()
        environ = os.environ
    default = Settings()
    return Settings(
        bootstrap=environ.get("KAFKA_BOOTSTRAP") or default.bootstrap,
        topic=environ.get("KAFKA_TOPIC") or default.topic,
        rejected_topic=environ.get("KAFKA_REJECTED_TOPIC") or default.rejected_topic,
    )


def check_local_postgres(url: str, name: str = "KAFKA_PG_URL") -> str:
    """Return `url` only if it can reach nothing but this computer."""
    if not url:
        raise SettingsError(f"{name} is not set (see kafka_transport/.env.example).")
    parsed = urlparse(url)
    if parsed.scheme not in ("postgresql", "postgres"):
        raise SettingsError(f"{name} must look like postgresql://USER:PASSWORD@localhost:5432/DBNAME")
    hosts = {parsed.hostname or ""}
    query = parse_qs(parsed.query)
    for key in ("host", "hostaddr"):  # libpq lets these override the host in the URL
        hosts.update(query.get(key, []))
    allowed = LOCAL_HOSTS | ({DOCKER_HOST_NAME} if os.getenv("KAFKA_PG_IN_DOCKER") == "1" else set())
    if "supabase" in url.lower() or any(h.lower() not in allowed for h in hosts):
        raise SettingsError(f"{name} must point at localhost. This experiment never writes anywhere else.")
    return url


def check_dataset(name: str) -> str:
    """Only datasets made for this experiment: star_kafka or star_kafka_<something>."""
    if not re.fullmatch(rf"{DATASET_PREFIX}(_\w+)?", name):
        raise SettingsError(f"KAFKA_BQ_DATASET {name!r} must be {DATASET_PREFIX} or start with {DATASET_PREFIX}_")
    return name
