"""The Discord failure alert (Ticket B3). Standard library only, so it can be tested without Airflow.

The webhook address is a secret: anyone who has it can post to the channel. It comes from the
DISCORD_WEBHOOK_URL environment variable and is never logged.

The message says which task failed, never why: error text can hold a password, a token or an
email address from an event description. The reason is in the task's log in Airflow.
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Optional
from urllib.parse import urlparse

log = logging.getLogger("alerts")

WEBHOOK_VARIABLE = "DISCORD_WEBHOOK_URL"
# Plain http is accepted only for a fake webhook on this computer.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal"}
SINKS = ["postgres", "bigquery"]   # the order of the mapped tasks
REJECT_TASK = "alert_on_rejects"


def build_message(task_id: str, sink: Optional[str], run_id: str, attempts: int,
                  rejected: Optional[dict] = None) -> str:
    lines = ["Memphis events pipeline (local Airflow): FAILED",
             f"Task: {task_id}" + (f" ({sink})" if sink else ""),
             f"Run: {run_id}",
             f"Attempts: {attempts}"]
    if rejected:
        lines.append("Rejected rows: " + ", ".join(f"{name} {count}" for name, count in sorted(rejected.items())))
    lines.append("What to do: docs/runbook.md")
    return "\n".join(lines)


def send(url: str, text: str, attempts: int = 3, pause: float = 2.0) -> bool:
    """Post `text`. NEVER raises, and never logs the address. True if the webhook accepted it."""
    if not url:
        log.warning("Alert not sent: %s is not set", WEBHOOK_VARIABLE)
        return False
    parsed = urlparse(url)
    if not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS)):
        log.warning("Alert not sent: %s must be an https address", WEBHOOK_VARIABLE)
        return False

    body = json.dumps({"content": text[:2000]}).encode("utf-8")   # Discord's length limit
    for attempt in range(1, attempts + 1):
        try:
            # Discord refuses urllib's default User-Agent, so name our own.
            request = urllib.request.Request(url, data=body, headers={
                "Content-Type": "application/json", "User-Agent": "mtsn-airflow-alert/1.0"})
            with urllib.request.urlopen(request, timeout=10):
                # The text is safe to log (no secrets, by construction); it records what was said.
                log.info("Alert sent:\n%s", text)
                return True
        except urllib.error.HTTPError as exc:
            problem = f"HTTP {exc.code}"
        except Exception as exc:   # the type only: the text of an error can contain the address
            problem = type(exc).__name__
        log.warning("Alert attempt %s of %s failed: %s", attempt, attempts, problem)
        if attempt < attempts:
            time.sleep(pause)
    log.error("Alert NOT sent. The run is still marked failed in Airflow.")
    return False


def rejected_counts(results) -> dict:
    """{sink: rejected} from the sensors' results, leaving out sinks that rejected nothing."""
    return {r["sink"]: r["rejected"] for r in results if r and r["rejected"]}


def on_failure(context) -> None:
    """Airflow calls this once, after a task's last retry has failed."""
    ti = context["ti"]
    index = getattr(ti, "map_index", -1)
    sink = SINKS[index] if index is not None and 0 <= index < len(SINKS) else None
    rejected = None
    if ti.task_id == REJECT_TASK:
        try:
            rejected = rejected_counts(ti.xcom_pull(task_ids="load.wait_caught_up", map_indexes=[0, 1]))
        except Exception as exc:   # the alert matters more than the counts
            log.warning("Could not read the rejected counts: %s", type(exc).__name__)
    send(os.environ.get(WEBHOOK_VARIABLE, ""),
         build_message(ti.task_id, sink, context["run_id"], ti.try_number, rejected))
