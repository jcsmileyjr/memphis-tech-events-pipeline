"""Snapshot storage, against a MOCKED S3 (moto). No server, no network, no real credentials.

Snapshots use the S3 API for portability. This project's cloud target is GCP (see B1 and B5).

All data here is synthetic. The "PII" marker is a made-up string that stands in for the contact
emails the real raw data contains; the tests check it never reaches a manifest or a log line.
"""

import importlib
import json
import logging
import os
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

import load
import snapshots
from conftest import ROOT, SMALL_FIXTURE

BUCKET = "test-snapshots"
FAKE_KEY_ID = "TESTKEYID0000000000"
FAKE_SECRET = "test-secret-value-never-logged"
PII_MARKER = "SYNTHETIC-CONTACT-MARKER-4471"


@pytest.fixture
def s3(monkeypatch):
    """A mocked S3 with an empty private bucket, and snapshot settings pointing at it."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")       # moto's own fake login, never a real one
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        monkeypatch.setenv(snapshots.ENV_BUCKET, BUCKET)
        monkeypatch.setenv(snapshots.ENV_ACCESS_KEY, FAKE_KEY_ID)
        monkeypatch.setenv(snapshots.ENV_SECRET_KEY, FAKE_SECRET)
        yield client


def stored_keys(client) -> list[str]:
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET)
    return sorted(o["Key"] for page in pages for o in page.get("Contents", []))


def synthetic_raw_payload() -> dict:
    def item(n, **fields):
        base = {"name": f"Synthetic meetup {n}", "date": "2026-10-0%d" % n, "time": "6:00 PM",
                "eventType": "In Person", "eventCategory": "Networking", "groupId": 9,
                "description": f"{PII_MARKER} for event {n}", "shortIntro": "Made up"}
        base.update(fields)
        return {"sys": {"id": f"syn-{n}", "createdAt": "2026-09-01T12:00:00.000Z",
                        "updatedAt": "2026-09-02T12:00:00.000Z"}, "fields": base}

    items = [item(1), item(2, groupId=None), item(3, eventType="virtual")]
    return {"extracted_at": "2026-12-12T00:00:00+00:00", "space_id": "synthetic", "environment": "test",
            "content_type": None, "total": len(items), "items": items,
            "includes": {"Entry": [], "Asset": []}}


# --- write, then read: identical bytes ------------------------------------------

def test_round_trip_returns_identical_bytes(s3):
    data = SMALL_FIXTURE.read_bytes()
    name = "events_clean_2026-12-12.json"
    snapshots.write_snapshot("clean", "2026-12-12", {name: data})

    assert snapshots.read_snapshot("clean", "2026-12-12") == {name: data}
    assert stored_keys(s3) == [f"clean/2026-12-12/{name}", "clean/2026-12-12/manifest.json"]


def test_raw_and_clean_are_separate_snapshots_with_their_own_manifests(s3):
    snapshots.write_snapshot("raw", "2026-12-12", {"events_2026-12-12.json": b'{"items": []}'})
    snapshots.write_snapshot("clean", "2026-12-12", {"events_clean_2026-12-12.json": b"[]"})
    assert snapshots.list_snapshots("raw") == ["2026-12-12"]
    assert snapshots.list_snapshots("clean") == ["2026-12-12"]
    assert "raw/2026-12-12/manifest.json" in stored_keys(s3)
    assert "clean/2026-12-12/manifest.json" in stored_keys(s3)


def test_manifest_has_checksums_and_no_event_content(s3):
    data = json.dumps(synthetic_raw_payload()).encode()
    manifest = snapshots.write_snapshot("raw", "2026-12-12", {"events_2026-12-12.json": data})

    assert manifest["files"] == [{"name": "events_2026-12-12.json", "size": len(data),
                                  "sha256": snapshots.sha256_hex(data)}]
    stored = s3.get_object(Bucket=BUCKET, Key="raw/2026-12-12/manifest.json")["Body"].read().decode()
    assert PII_MARKER not in stored


def test_clean_manifest_records_the_row_count(s3):
    manifest = snapshots.write_snapshot("clean", "2026-12-12",
                                        {"events_clean_2026-12-12.json": SMALL_FIXTURE.read_bytes()})
    assert manifest["row_count"] == 5


def test_a_changed_file_fails_the_checksum(s3):
    name = "events_clean_2026-12-12.json"
    snapshots.write_snapshot("clean", "2026-12-12", {name: b'[{"a": 1}]'})
    s3.put_object(Bucket=BUCKET, Key=f"clean/2026-12-12/{name}", Body=b'[{"a": 2}]')  # same size, other bytes
    with pytest.raises(snapshots.SnapshotIntegrityError, match="does not match its manifest"):
        snapshots.read_snapshot("clean", "2026-12-12")


def test_a_file_missing_from_the_bucket_is_an_integrity_error(s3):
    name = "events_clean_2026-12-12.json"
    snapshots.write_snapshot("clean", "2026-12-12", {name: b"[]"})
    s3.delete_object(Bucket=BUCKET, Key=f"clean/2026-12-12/{name}")
    with pytest.raises(snapshots.SnapshotIntegrityError, match="missing"):
        snapshots.read_snapshot("clean", "2026-12-12")


# --- never silently overwritten -------------------------------------------------

def test_same_day_rerun_refuses_to_overwrite(s3):
    name = "events_clean_2026-12-12.json"
    snapshots.write_snapshot("clean", "2026-12-12", {name: b'["first"]'})
    with pytest.raises(snapshots.SnapshotExists, match="already exists"):
        snapshots.write_snapshot("clean", "2026-12-12", {name: b'["second"]'})
    assert snapshots.read_snapshot("clean", "2026-12-12") == {name: b'["first"]'}


def test_overwrite_only_with_the_explicit_setting(s3, monkeypatch):
    name = "events_clean_2026-12-12.json"
    snapshots.write_snapshot("clean", "2026-12-12", {name: b'["first"]'})
    monkeypatch.setenv(snapshots.ENV_OVERWRITE, "true")
    snapshots.write_snapshot("clean", "2026-12-12", {name: b'["second"]'})
    assert snapshots.read_snapshot("clean", "2026-12-12") == {name: b'["second"]'}


def test_an_unfinished_snapshot_without_a_manifest_can_be_rewritten(s3):
    name = "events_clean_2026-12-12.json"
    s3.put_object(Bucket=BUCKET, Key=f"clean/2026-12-12/{name}", Body=b"half written")  # crashed before manifest
    assert snapshots.list_snapshots("clean") == []
    snapshots.write_snapshot("clean", "2026-12-12", {name: b"[]"})
    assert snapshots.read_snapshot("clean", "2026-12-12") == {name: b"[]"}


# --- keys ------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["", "../x", "a/b", "2026-12-12/", "..", "x y", "-lead"])
def test_unsafe_keys_are_rejected(s3, key):
    with pytest.raises(snapshots.SnapshotError, match="Invalid snapshot key"):
        snapshots.read_snapshot("clean", key)
    with pytest.raises(snapshots.SnapshotError, match="Invalid snapshot key"):
        snapshots.write_snapshot("clean", key, {"f.json": b"[]"})


def test_key_comes_from_the_date_in_the_local_file_name():
    assert snapshots.key_from_filename(Path("data/clean/events_clean_2026-12-12.json")) == "2026-12-12"
    assert snapshots.key_from_filename(Path("data/raw/events_2026-01-05.json")) == "2026-01-05"
    with pytest.raises(snapshots.SnapshotError):
        snapshots.key_from_filename(Path("events.json"))


def test_list_returns_only_complete_snapshots_oldest_first(s3):
    for day in ("2026-12-12", "2026-12-05"):
        snapshots.write_snapshot("clean", day, {f"events_clean_{day}.json": b"[]"})
    s3.put_object(Bucket=BUCKET, Key="clean/2026-12-19/events_clean_2026-12-19.json", Body=b"[]")  # no manifest
    assert snapshots.list_snapshots("clean") == ["2026-12-05", "2026-12-12"]


# --- missing key: clear error ----------------------------------------------------

def test_missing_key_error_lists_what_exists(s3):
    snapshots.write_snapshot("clean", "2026-12-05", {"events_clean_2026-12-05.json": b"[]"})
    with pytest.raises(snapshots.SnapshotNotFound) as info:
        snapshots.read_snapshot("clean", "2030-01-01")
    assert "2030-01-01" in str(info.value) and "2026-12-05" in str(info.value)


def test_load_snapshot_with_a_missing_key_exits_with_a_clear_message(s3, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["load.py", "--snapshot", "2030-01-01"])
    with pytest.raises(SystemExit) as info:
        load.main()
    message = str(info.value.code)
    assert "Cannot load snapshot '2030-01-01'" in message and "No clean snapshot" in message


# --- missing credentials: clear error, never a crash of a normal run ------------

def test_missing_credentials_error_names_the_variables_not_values(monkeypatch):
    monkeypatch.setenv(snapshots.ENV_BUCKET, BUCKET)
    with pytest.raises(snapshots.SnapshotConfigError) as info:
        snapshots.load_settings()
    assert snapshots.ENV_ACCESS_KEY in str(info.value) and snapshots.ENV_SECRET_KEY in str(info.value)
    assert BUCKET not in str(info.value)


def test_load_snapshot_with_no_settings_exits_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["load.py", "--snapshot", "2026-12-12"])
    with pytest.raises(SystemExit) as info:
        load.main()
    message = str(info.value.code)
    assert snapshots.ENV_BUCKET in message and "missing" in message


def test_load_snapshot_with_an_unreachable_bucket_exits_cleanly(s3, monkeypatch):
    def broken(_settings):
        raise ConnectionError(f"could not connect using {FAKE_SECRET}")

    monkeypatch.setattr(snapshots, "make_client", broken)
    monkeypatch.setattr(sys, "argv", ["load.py", "--snapshot", "2026-12-12"])
    with pytest.raises(SystemExit) as info:
        load.main()
    assert "ConnectionError" in str(info.value.code)
    assert FAKE_SECRET not in str(info.value.code)  # only the exception type is shown


def test_snapshot_and_file_cannot_be_combined(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["load.py", "--snapshot", "2026-12-12", "--file", "x.json"])
    with pytest.raises(SystemExit) as info:
        load.main()
    assert info.value.code == 2  # argparse usage error


def test_a_failed_snapshot_write_never_raises_and_never_logs_secrets(s3, tmp_path, monkeypatch, caplog):
    path = tmp_path / "events_clean_2026-12-12.json"
    path.write_bytes(b"[]")

    def broken(_settings):
        raise ConnectionError(f"endpoint refused, key {FAKE_KEY_ID} secret {FAKE_SECRET}")

    monkeypatch.setattr(snapshots, "make_client", broken)
    with caplog.at_level(logging.DEBUG):
        assert snapshots.try_write_snapshot("clean", [path]) is False
    assert "pipeline continues" in caplog.text
    assert FAKE_SECRET not in caplog.text and FAKE_KEY_ID not in caplog.text


def test_bucket_set_without_credentials_warns_and_carries_on(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(snapshots.ENV_BUCKET, BUCKET)
    path = tmp_path / "events_clean_2026-12-12.json"
    path.write_bytes(b"[]")
    with caplog.at_level(logging.INFO, logger="snapshots"):
        assert snapshots.try_write_snapshot("clean", [path]) is False
    assert "pipeline continues" in caplog.text and snapshots.ENV_ACCESS_KEY in caplog.text


def test_a_same_day_rerun_through_the_hook_warns_and_keeps_the_first(s3, tmp_path, caplog):
    path = tmp_path / "events_clean_2026-12-12.json"
    path.write_bytes(b'["first"]')
    assert snapshots.try_write_snapshot("clean", [path]) is True
    path.write_bytes(b'["second"]')
    with caplog.at_level(logging.INFO, logger="snapshots"):
        assert snapshots.try_write_snapshot("clean", [path]) is False
    assert "already exists" in caplog.text
    assert snapshots.read_snapshot("clean", "2026-12-12")[path.name] == b'["first"]'


# --- disabled when unconfigured ----------------------------------------------------

def test_unconfigured_means_one_info_line_and_no_s3_client(tmp_path, monkeypatch, caplog):
    def must_not_be_called(_settings):
        raise AssertionError("an S3 client was created although snapshots are not configured")

    monkeypatch.setattr(snapshots, "make_client", must_not_be_called)
    path = tmp_path / "events_clean_2026-12-12.json"
    path.write_bytes(b"[]")
    with caplog.at_level(logging.DEBUG):
        assert snapshots.try_write_snapshot("clean", [path]) is False

    records = [r for r in caplog.records if r.name == "snapshots"]
    assert len(records) == 1 and records[0].levelno == logging.INFO  # INFO: the run summary only shows WARNING/ERROR
    assert snapshots.ENV_BUCKET in records[0].getMessage()


# --- the pipeline steps ----------------------------------------------------------

def test_transform_without_settings_behaves_as_before(tmp_path, monkeypatch, caplog):
    import transform

    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "events_2026-12-12.json").write_text(json.dumps(synthetic_raw_payload()))
    with caplog.at_level(logging.INFO):
        transform.main()

    # the local file is still written (named with today's date, which depends on the clock)
    assert len(list((tmp_path / "data" / "clean").glob("events_clean_*.json"))) == 1
    assert [r for r in caplog.records if r.name == "snapshots"][0].levelno == logging.INFO
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "snapshots"]


def test_transform_with_settings_writes_the_clean_snapshot_and_keeps_the_local_file(s3, tmp_path, monkeypatch):
    import transform

    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "events_2026-12-12.json").write_text(json.dumps(synthetic_raw_payload()))
    transform.main()

    local = next((tmp_path / "data" / "clean").glob("events_clean_*.json"))  # dated by the clock, so find it
    assert snapshots.read_snapshot("clean", snapshots.key_from_filename(local)) == {local.name: local.read_bytes()}


def test_extract_with_settings_writes_the_untouched_raw_file(s3, tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENTFUL_SPACE_ID", "synthetic")
    monkeypatch.setenv("CONTENTFUL_ACCESS_TOKEN", "synthetic")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)  # never read the real .env
    monkeypatch.delitem(sys.modules, "extract", raising=False)
    extract = importlib.import_module("extract")
    monkeypatch.delitem(sys.modules, "extract")  # do not leave a module bound to synthetic settings behind

    payload = synthetic_raw_payload()
    monkeypatch.setattr(extract, "extract_all", lambda: payload)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(extract, "RAW_DIR", Path("data/raw"))
    extract.main()

    local = next((tmp_path / "data" / "raw").glob("events_*.json"))
    key = snapshots.key_from_filename(local)
    assert snapshots.read_snapshot("raw", key) == {local.name: local.read_bytes()}


def test_load_dotenv_does_nothing_during_tests(tmp_path):
    """A module that calls load_dotenv() on import must not bring real settings back."""
    from dotenv import load_dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("SNAPSHOT_S3_BUCKET=decoy-bucket\n", encoding="utf-8")

    assert load_dotenv(env_file) is False
    assert snapshots.ENV_BUCKET not in os.environ


# --- the bucket is private ---------------------------------------------------------

def test_compose_file_sets_no_public_access_and_binds_to_localhost():
    compose = ROOT / "docker-compose.yml"
    if not compose.is_file():  # the pipeline Docker test image does not contain it
        pytest.skip("docker-compose.yml is not in this environment")
    lines = [ln.split("#", 1)[0] for ln in compose.read_text(encoding="utf-8").splitlines()]
    text = "\n".join(lines).lower()

    for forbidden in ("anonymous", "public-read", "download", "--policy", "put-bucket-policy",
                      "put-bucket-acl", "--acl"):
        assert forbidden not in text, f"docker-compose.yml mentions {forbidden!r}"
    published = [ln.strip() for ln in lines if ln.strip().startswith("- \"") and ":" in ln and "/" not in ln]
    assert published, "no published ports found; the check would prove nothing"
    assert all(p.startswith('- "127.0.0.1:') for p in published), published


def test_env_example_holds_placeholders_only():
    example = (ROOT / ".env.example")
    if not example.is_file():
        pytest.skip(".env.example is not in this environment")
    for line in example.read_text(encoding="utf-8").splitlines():
        if line.startswith("SNAPSHOT_"):
            assert line.split("=", 1)[1] == "", f"{line.split('=')[0]} must be empty in .env.example"
