"""The three-failure drill (Ticket B3). Breaks one thing for one run, using test values only.

    .\\.venv\\Scripts\\python.exe orchestration/drill.py bad-token
    .\\.venv\\Scripts\\python.exe orchestration/drill.py rejected-row
    .\\.venv\\Scripts\\python.exe orchestration/drill.py unreachable-db
    .\\.venv\\Scripts\\python.exe orchestration/drill.py recover      # a healthy run

Run it from the project folder, with Redpanda, the snapshot server and Airflow started.
ALERTS ARE REAL: each drill posts to the webhook in .env.airflow.

No file with settings is edited. A drill restarts Airflow with one value overridden in this
process's environment (that wins over .env.airflow), and puts it back afterwards, even on Ctrl+C.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

COMPOSE = ["docker", "compose", "--env-file", ".env.airflow", "-f", "orchestration/compose.yml",
           "up", "-d", "--wait", "--wait-timeout", "420"]
SCHEDULER = "mtsn-airflow-airflow-scheduler-1"
METADATA = "mtsn-airflow-postgres-1"
# Fixed before anything else can change it, so only a drill's own override reaches Compose.
BASE_ENV = dict(os.environ)

REJECTED_KEY = "drill-rejected"
GOOD_SNAPSHOT = "2026-12-12"
DRILLS = {
    "bad-token": {"CONTENTFUL_ACCESS_TOKEN": "drill-bad-token"},
    "unreachable-db": {"LOCAL_PG_PORT": "1"},
    "rejected-row": {},
    "recover": {},
}


def run(command, env=None) -> str:
    done = subprocess.run(command, cwd=ROOT, env=env or BASE_ENV, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        sys.exit(f"Command failed: {' '.join(command[:4])}\n{done.stderr[-1500:]}")
    return done.stdout


def start_airflow(overrides: dict) -> None:
    run(COMPOSE, env={**BASE_ENV, **overrides})
    time.sleep(20)   # the scheduler needs a moment after it reports healthy


def query(sql: str) -> list[list[str]]:
    out = run(["docker", "exec", METADATA, "psql", "-U", "airflow", "-d", "airflow", "-At", "-F", "\t", "-c", sql])
    return [line.split("\t") for line in out.splitlines() if line]


def seed_rejected_snapshot() -> None:
    """Three real rows plus one made-up row with a group that does not exist, in the LOCAL bucket."""
    from dotenv import dotenv_values

    import snapshots

    settings_env = {k: v for k, v in dotenv_values(ROOT / ".env").items() if k.startswith("SNAPSHOT_") and v}
    endpoint = settings_env.get(snapshots.ENV_ENDPOINT, "")
    if urlparse(endpoint).hostname not in {"localhost", "127.0.0.1"}:
        sys.exit("Refusing: the drill only writes to a snapshot bucket on this computer")
    settings = snapshots.load_settings(settings_env)

    good = snapshots.read_snapshot("clean", GOOD_SNAPSHOT, settings)[snapshots.clean_filename(GOOD_SNAPSHOT)]
    rows = json.loads(good)[:3]
    rows.append({**rows[0], "event_id": "drill-rejected-row", "group_id": 999999})
    data = json.dumps(rows, ensure_ascii=False).encode("utf-8")
    try:
        snapshots.write_snapshot("clean", REJECTED_KEY, {snapshots.clean_filename(REJECTED_KEY): data}, settings)
        print(f"wrote test snapshot clean/{REJECTED_KEY}: 3 good rows, 1 bad")
    except snapshots.SnapshotExists:
        print(f"test snapshot clean/{REJECTED_KEY} is already there")


def trigger_and_wait(name: str, snapshot: str) -> str:
    run_id = f"drill_{name}_{datetime.now():%Y%m%d_%H%M%S}"
    command = ["docker", "exec", SCHEDULER, "airflow", "dags", "trigger", "memphis_events", "--run-id", run_id]
    if snapshot:
        command += ["--conf", json.dumps({"snapshot": snapshot})]
    run(command)
    print(f"run {run_id} started; waiting for it to finish")
    for _ in range(90):
        time.sleep(10)
        state = query(f"SELECT state FROM dag_run WHERE run_id = '{run_id}'")
        if state and state[0][0] in ("success", "failed"):
            return run_id
    sys.exit(f"Run {run_id} did not finish in 15 minutes. Look at it in the Airflow web page.")


def report(run_id: str) -> None:
    print(f"\nRun {run_id}: {query(f'SELECT state FROM dag_run WHERE run_id = {chr(39)}{run_id}{chr(39)}')[0][0]}")
    rows = query("SELECT task_id, rendered_map_index, state, try_number FROM task_instance "
                 f"WHERE run_id = '{run_id}' ORDER BY start_date NULLS LAST, task_id")
    for task_id, sink, state, tries in rows:
        print(f"  {task_id:20} {sink:9} {state:16} attempts={tries}")

    logs = run(["docker", "exec", SCHEDULER, "sh", "-c",
                f"grep -rhE 'Alert|totals:|message\\(s\\) rejected' "
                f"'/opt/airflow/logs/dag_id=memphis_events/run_id={run_id}' || true"])
    print("\nAlert and row-count lines from the task logs:")
    found = []
    for line in logs.splitlines():
        match = re.search(r'"event":"((?:[^"\\]|\\.)*)"', line)
        if match:
            text = json.loads(f'"{match.group(1)}"')
            if text.startswith("Alert") or "totals:" in text or "rejected" in text:
                found.append(re.sub(r"^\S+ \S+ INFO ", "", text))
    for text in sorted(set(found)):
        print("  " + text.replace("\n", "\n    "))
    if not any(t.startswith("Alert") for t in found):
        print("  (no alert)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("drill", choices=DRILLS)
    name = parser.parse_args().drill

    snapshot = ""
    if name == "rejected-row":
        seed_rejected_snapshot()
        snapshot = REJECTED_KEY

    overrides = DRILLS[name]
    print(f"starting Airflow {'with ' + ', '.join(overrides) + ' overridden' if overrides else 'with normal settings'}")
    try:
        start_airflow(overrides)
        report(trigger_and_wait(name, snapshot))
    finally:
        if overrides:
            print("\nputting the normal settings back")
            run(COMPOSE)


if __name__ == "__main__":
    main()
