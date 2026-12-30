"""Create .env.airflow, the settings file for local Airflow (Ticket B3).

    .\\.venv\\Scripts\\python.exe orchestration/setup_env.py

* Makes up random keys for Airflow's own use.
* Copies from .env only the settings named in COPIED, plus the LOCAL Postgres login taken
  from KAFKA_PG_URL. DATABASE_URL (Supabase) is never copied.
* Records where the two Google sign-in files should be (folder paths only; each folder gets an adc.json).
* Never prints a value and never changes a line that .env.airflow already has.

.env.airflow is ignored by Git and by Docker (the ".env.*" patterns).
"""

import base64
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / ".env.airflow"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ADC_DIR = Path.home() / ".mtsn-gcp"   # outside the repository
COPIED = ["CONTENTFUL_SPACE_ID", "CONTENTFUL_ACCESS_TOKEN", "CONTENTFUL_ENVIRONMENT", "CONTENTFUL_CONTENT_TYPE",
          "SNAPSHOT_S3_BUCKET", "SNAPSHOT_S3_ACCESS_KEY_ID", "SNAPSHOT_S3_SECRET_ACCESS_KEY",
          "SNAPSHOT_S3_REGION", "BQ_PROJECT", "BQ_LOCATION"]


def local_postgres() -> dict[str, str]:
    url = urlparse((dotenv_values(ROOT / ".env").get("KAFKA_PG_URL") or "").strip())
    if url.hostname not in LOCAL_HOSTS or url.query:
        sys.exit("KAFKA_PG_URL in .env must be a plain localhost URL. Nothing was written.")
    return {
        "LOCAL_PG_USER": unquote(url.username or ""),
        "LOCAL_PG_PASSWORD": unquote(url.password or ""),
        "LOCAL_PG_PORT": str(url.port or 5432),
        "LOCAL_PG_DBNAME": url.path.lstrip("/"),
    }


def main() -> None:
    wanted = {
        "AIRFLOW_FERNET_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
        "AIRFLOW_JWT_SECRET": secrets.token_urlsafe(48),
        "AIRFLOW_META_PASSWORD": secrets.token_urlsafe(24),
        **local_postgres(),
        "MTSN_LOADER_ADC_DIR": str(ADC_DIR / "loader"),
        "MTSN_DBT_ADC_DIR": str(ADC_DIR / "dbt"),
    }
    source = dotenv_values(ROOT / ".env")
    wanted.update({name: source[name].strip() for name in COPIED if (source.get(name) or "").strip()})
    have = set(dotenv_values(TARGET)) if TARGET.exists() else set()
    new = {name: value for name, value in wanted.items() if name not in have}
    bad = [name for name, value in new.items() if not value or "'" in value or "\n" in value]
    if bad:
        sys.exit(f"Empty or unusable value for: {', '.join(bad)}. Nothing was written.")

    if new:
        old = TARGET.read_text(encoding="utf-8") if TARGET.exists() else (
            "# Local Airflow only. Never commit this file.\n")
        # Single quotes: Compose then takes the value literally, "$" included.
        TARGET.write_text(old + "".join(f"{n}='{v}'\n" for n, v in new.items()), encoding="utf-8")
    print(f"{TARGET.name}: added {', '.join(new) or 'nothing'}; kept {len(have)} existing setting(s)")


if __name__ == "__main__":
    main()
