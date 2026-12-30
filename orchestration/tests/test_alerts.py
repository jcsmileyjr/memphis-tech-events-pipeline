"""The failure alert against a fake webhook (Ticket B3, acceptance criterion 4). No Airflow needed."""

import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dags"))
import alerts  # noqa: E402

SECRET = "token-that-must-never-be-logged"


@pytest.fixture
def webhook():
    """A local server. `.messages` are what arrived; `.status` is what it answers."""
    state = SimpleNamespace(messages=[], status=204)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.messages.append(json.loads(body)["content"])
            self.send_response(state.status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/{SECRET}"
    yield state
    server.shutdown()


def context(task_id, map_index=-1, attempts=3, results=None):
    ti = SimpleNamespace(task_id=task_id, map_index=map_index, try_number=attempts,
                         xcom_pull=lambda **_: results)
    return {"ti": ti, "run_id": "manual__test", "exception": RuntimeError("password=hunter2 a@b.com")}


def test_message_names_the_task_and_sink_and_leaks_nothing(webhook, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(alerts.WEBHOOK_VARIABLE, webhook.url)
    alerts.on_failure(context("load.consume", map_index=1))
    [message] = webhook.messages
    assert "Task: load.consume (bigquery)" in message and "Attempts: 3" in message
    for secret in ("hunter2", "a@b.com", SECRET):
        assert secret not in message
    assert message in caplog.text   # the log records exactly what was posted
    assert SECRET not in caplog.text and "hunter2" not in caplog.text


def test_rejected_rows_are_counted_per_sink(webhook, monkeypatch):
    monkeypatch.setenv(alerts.WEBHOOK_VARIABLE, webhook.url)
    results = [{"sink": "postgres", "rejected": 1}, {"sink": "bigquery", "rejected": 2}]
    alerts.on_failure(context(alerts.REJECT_TASK, results=results))
    assert "Rejected rows: bigquery 2, postgres 1" in webhook.messages[0]


def test_nothing_rejected_means_no_counts():
    assert alerts.rejected_counts([{"sink": "postgres", "rejected": 0}, None]) == {}


def test_a_refusing_webhook_is_tried_three_times_then_given_up(webhook, caplog):
    webhook.status = 500
    assert alerts.send(webhook.url, "hello", pause=0) is False
    assert len(webhook.messages) == 3
    assert "HTTP 500" in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize("url", ["", f"http://example.com/{SECRET}", "not a url",
                                 f"http://127.0.0.1:1/{SECRET}"])
def test_bad_or_missing_addresses_never_raise_or_leak(url, caplog):
    assert alerts.send(url, "hello", pause=0) is False
    assert SECRET not in caplog.text
