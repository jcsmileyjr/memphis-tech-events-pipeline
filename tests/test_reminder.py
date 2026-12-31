"""orchestration/reminder.py (Ticket B4): offline. No Docker, no database, nothing sent."""

import json

import pytest

# The pipeline Docker test image has no orchestration folder.
reminder = pytest.importorskip("orchestration.reminder")

ALL = "\n".join(reminder.NEEDED.values())


def fake_docker(names=ALL, paused="False"):
    def run(*args):
        if args[0] == "ps":
            return names
        return "a warning\n" + json.dumps([{"dag_id": "memphis_events", "is_paused": paused}])
    return run


def test_everything_running_is_ready():
    assert reminder.check(run=fake_docker(), is_open=lambda port: True) == []
    assert reminder.message([]).endswith("is ready.")


def test_docker_off_and_postgres_off_are_both_named():
    problems = reminder.check(run=lambda *args: None, is_open=lambda port: False)
    assert problems[0] == "Docker: not running" and "Local Postgres" in problems[1]
    assert "NOT READY" in reminder.message(problems)


def test_a_missing_container_a_paused_dag_and_metabase_are_reported():
    names = ALL.replace("mtsn-redpanda", "") + "\n" + reminder.METABASE
    problems = reminder.check(run=fake_docker(names, paused="True"), is_open=lambda port: True)
    assert len(problems) == 3
    assert any(p.startswith("Redpanda") for p in problems)
    assert any("paused" in p for p in problems) and any("Metabase" in p for p in problems)


def test_dry_run_sends_nothing(monkeypatch, capsys):
    monkeypatch.setattr(reminder, "check", lambda **kwargs: [])
    monkeypatch.setattr(reminder.alerts, "send", lambda *args: pytest.fail("a message was sent"))
    assert reminder.main(["--dry-run"]) == 0
    assert "ready" in capsys.readouterr().out
