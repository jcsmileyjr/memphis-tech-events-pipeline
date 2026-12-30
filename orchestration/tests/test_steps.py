"""Offline tests for orchestration/steps.py and the container-only database rule (Ticket B3).

    .\\.venv\\Scripts\\python.exe -m pytest orchestration/tests

The bucket is mocked (moto). Nothing real is read or written.
"""

import subprocess
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

import snapshots
from kafka_transport.settings import SettingsError, check_local_postgres
from orchestration import steps


@pytest.fixture
def bucket(monkeypatch):
    for name, value in {snapshots.ENV_BUCKET: "test-snapshots", snapshots.ENV_ACCESS_KEY: "test",
                        snapshots.ENV_SECRET_KEY: "test"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(snapshots.ENV_ENDPOINT, raising=False)
    monkeypatch.delenv(snapshots.ENV_OVERWRITE, raising=False)
    monkeypatch.setattr(snapshots, "_load_env_file", lambda: None)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-snapshots")
        yield


def files(folder, raw="raw", clean="[1]", day="2026-01-02", raw_day=None):
    (folder / f"events_{raw_day or day}.json").write_text(raw, encoding="utf-8")
    (folder / f"events_clean_{day}.json").write_text(clean, encoding="utf-8")
    return folder, folder


def test_bucket_writes_both_layers_and_a_retry_is_fine(bucket, tmp_path):
    assert steps.bucket(*files(tmp_path)) == "2026-01-02"
    assert steps.bucket(*files(tmp_path, raw="pulled later")) == "2026-01-02"
    assert snapshots.list_snapshots("raw") == ["2026-01-02"]


def test_bucket_fails_instead_of_keeping_older_clean_data(bucket, tmp_path):
    steps.bucket(*files(tmp_path))
    with pytest.raises(SystemExit, match="DIFFERENT"):
        steps.bucket(*files(tmp_path, clean="[2]"))
    assert snapshots.read_snapshot("clean", "2026-01-02")["events_clean_2026-01-02.json"] == b"[1]"


def test_bucket_fails_when_the_files_are_from_different_days(bucket, tmp_path):
    with pytest.raises(SystemExit, match="different days"):
        steps.bucket(*files(tmp_path, raw_day="2026-01-01"))


DOCKER_URL = "postgresql://u:p@host.docker.internal:5432/memphis_kafka"


def test_the_docker_host_name_is_refused_unless_switched_on(monkeypatch):
    monkeypatch.delenv("KAFKA_PG_IN_DOCKER", raising=False)
    with pytest.raises(SettingsError):
        check_local_postgres(DOCKER_URL)
    monkeypatch.setenv("KAFKA_PG_IN_DOCKER", "1")
    assert check_local_postgres(DOCKER_URL) == DOCKER_URL


@pytest.mark.parametrize("url", [
    "postgresql://u:p@db.example.supabase.co:5432/postgres",
    "postgresql://u:p@example.com:5432/x",
    "postgresql://u:p@host.docker.internal:5432/x?host=example.com",
])
def test_the_switch_allows_nothing_else(monkeypatch, url):
    monkeypatch.setenv("KAFKA_PG_IN_DOCKER", "1")
    with pytest.raises(SettingsError):
        check_local_postgres(url)


@pytest.mark.parametrize("step", ["bucket", "publish --key x"])
def test_the_result_and_the_logs_share_one_stream_and_the_result_is_last(step):
    """Airflow reads the last line. With two streams, Docker may put a log line after it."""
    code = ("import sys, logging; from orchestration import steps\n"
            "def fake(*a): logging.getLogger('steps').info('a log line'); return 'THE-RESULT'\n"
            "steps.bucket = steps.publish = fake\n"
            f"sys.argv = ['steps.py', *{step.split()!r}]; steps.main()")
    done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2],
                          capture_output=True, text=True, check=True)
    assert done.stderr == ""
    assert done.stdout.splitlines()[-1] == "THE-RESULT" and "a log line" in done.stdout
