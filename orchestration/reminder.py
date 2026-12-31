"""The Monday 9:00 AM readiness message (Ticket B4). Runs on this computer, NOT in Docker.

    python orchestration/reminder.py --dry-run    # check and print; send nothing
    python orchestration/reminder.py              # check and post to the Discord channel

Windows Task Scheduler starts it one hour before the DAG's 10:00 run (docs/runbook.md). It has to
live outside Docker: if Docker is off, Airflow cannot send anything. It always sends a message,
so no message means this computer was off or asleep.

It only looks; it starts and stops nothing. The webhook address comes from .env.airflow and is
never printed.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestration" / "dags"))

import alerts  # noqa: E402

SCHEDULER = "mtsn-airflow-airflow-scheduler-1"
NEEDED = {
    "snapshot server": "mtsn-snapshots-s3-1",
    "Redpanda": "mtsn-redpanda",
    "Airflow database": "mtsn-airflow-postgres-1",
    "Airflow web server": "mtsn-airflow-airflow-apiserver-1",
    "Airflow scheduler": SCHEDULER,
    "Airflow DAG processor": "mtsn-airflow-airflow-dag-processor-1",
}
METABASE = "mtsn-bi-metabase-1"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # no console flashes when run by the scheduler


def docker(*args: str) -> str | None:
    """The command's output, or None if Docker could not do it."""
    try:
        done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            return True
    except OSError:
        return False


def dag_is_paused(run=docker) -> bool | None:
    """True or False, or None if Airflow could not say."""
    out = run("exec", SCHEDULER, "airflow", "dags", "list", "-o", "json")
    try:
        # Airflow can print warnings first; the list is the last line that starts with "[{".
        line = next(l for l in reversed((out or "").splitlines()) if l.startswith("[{"))
        value = next(d for d in json.loads(line) if d["dag_id"] == "memphis_events")["is_paused"]
    except (StopIteration, ValueError, KeyError):
        return None
    return str(value).lower() == "true"


def check(run=docker, is_open=port_open, postgres_port: int = 5432) -> list[str]:
    """What is wrong, in plain words. Empty means ready."""
    problems = []
    if not is_open(postgres_port):
        problems.append(f"Local Postgres: not answering on port {postgres_port}")
    names = run("ps", "--format", "{{.Names}}")
    if names is None:
        return ["Docker: not running", *problems]
    running = set(names.split())
    problems += [f"{label}: not running" for label, name in NEEDED.items() if name not in running]
    if SCHEDULER in running:
        paused = dag_is_paused(run)
        if paused is None:
            problems.append("Airflow: could not read the DAG")
        elif paused:
            problems.append("The memphis_events DAG is paused, so it will not run")
    if METABASE in running:
        problems.append("Metabase is running and takes memory Airflow needs: stop it")
    return problems


def message(problems: list[str]) -> str:
    if not problems:
        return "Memphis events: the weekly run at 10:00 AM is ready."
    return "\n".join(["Memphis events: the weekly run at 10:00 AM is NOT READY",
                      *[f"- {p}" for p in problems],
                      "What to do: docs/runbook.md, \"Start\""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print the message; send nothing")
    args = parser.parse_args(argv)

    settings = dotenv_values(ROOT / ".env.airflow")
    text = message(check(postgres_port=int(settings.get("LOCAL_PG_PORT") or 5432)))
    print(text)
    if args.dry_run:
        return 0
    webhook = os.environ.get(alerts.WEBHOOK_VARIABLE) or settings.get(alerts.WEBHOOK_VARIABLE) or ""
    return 0 if alerts.send(webhook, text) else 1


if __name__ == "__main__":
    sys.exit(main())
