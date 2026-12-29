"""Check the Airflow task image (Ticket B3, acceptance criterion 1).

    python orchestration/check_image.py              # checks mtsn-tasks:local
    python orchestration/check_image.py IMAGE

Needs Docker and a built image. Every container runs with no network and only made-up values,
so nothing real can be read or written. Exits 1 if any check fails.
"""

import subprocess
import sys

IMAGE = sys.argv[1] if len(sys.argv) > 1 else "mtsn-tasks:local"

# Made-up values: dbt only needs them to be present to read the project.
FAKE_ENV = {"DBT_LOCAL_PASSWORD": "not-a-real-password", "BQ_PROJECT": "not-a-real-project"}


def run(script: str, workdir: str = "/app") -> subprocess.CompletedProcess:
    env = [item for name, value in FAKE_ENV.items() for item in ("-e", f"{name}={value}")]
    return subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "-w", workdir, *env, IMAGE, "sh", "-c", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )


CHECKS = [
    ("runs as a non-root user", 'test "$(id -u)" != 0', "/app"),
    ("no .env or key files",
     "! find / -xdev \\( -name '.env*' -o -name '*-key.json' -o -name 'application_default_credentials.json' \\)"
     " 2>/dev/null | grep .", "/app"),
    ("no tests or pytest", "test ! -e /app/tests && test ! -e /app/kafka_transport/tests && ! python -c 'import pytest'",
     "/app"),
    ("no Supabase dbt target", "test ! -e /app/dbt/profiles.yml && ! grep -iE '^ +supabase:' orchestration/profiles.yml",
     "/app"),
    ("pipeline packages are consistent", "pip check", "/app"),
    ("dbt packages are consistent", "/opt/dbt/bin/pip check", "/app"),
    ("Kafka, BigQuery and pipeline code import",
     "python -c 'import load, bq_load, snapshots, kafka_transport.consume, kafka_transport.produce,"
     " kafka_transport.sink_postgres, kafka_transport.sink_bigquery, kafka_transport.compare,"
     " confluent_kafka, google.cloud.bigquery'", "/app"),
    ("run_summary.py runs", "python scripts/run_summary.py --help", "/app"),
    ("dbt_summary.py runs", "python scripts/dbt_summary.py --help", "/app"),
    ("reconcile_marts.py runs", "python scripts/reconcile_marts.py --help", "/app"),
    ("steps.py runs", "python orchestration/steps.py --help", "/app"),
    ("dbt is installed", "dbt --version", "/app"),
    ("dbt reads the project for local Postgres", "dbt parse --target local", "/app/dbt"),
    ("dbt reads the project for BigQuery", "DBT_SOURCE_SCHEMA=star_kafka dbt parse --target bigquery", "/app/dbt"),
]


def main() -> int:
    failed = 0
    for name, script, workdir in CHECKS:
        done = run(script, workdir)
        ok = done.returncode == 0
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print((done.stdout + done.stderr)[-1500:])
    print(f"\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed for {IMAGE}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
