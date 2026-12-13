"""Optional check against the real local S3 server from docker-compose.yml.

SKIPPED BY DEFAULT: it only runs when SNAPSHOT_IT=1 is set, and it is never part of the
Docker CI job (which has no network). To run it:

    docker compose up -d
    $env:SNAPSHOT_IT = "1"; python -m pytest tests/test_snapshots_integration.py -v

The SNAPSHOT_S3_* settings come from the environment or from .env. It writes only keys that
start with "integration-test-" and deletes them afterwards. Nothing real is stored.
"""

import os
import uuid
from pathlib import Path

import pytest

import snapshots

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parent.parent

# Read once, at import: the autouse fixture in conftest.py clears these variables for every test.
_SETTINGS_ENV = {}
if os.getenv("SNAPSHOT_IT") == "1":
    from dotenv import dotenv_values

    _SETTINGS_ENV = {**dotenv_values(ROOT / ".env"),
                     **{k: v for k, v in os.environ.items() if k.startswith("SNAPSHOT_S3_")}}


@pytest.fixture
def live():
    if os.getenv("SNAPSHOT_IT") != "1":
        pytest.skip("integration test: set SNAPSHOT_IT=1 and start `docker compose up -d`")
    settings = snapshots.load_settings(_SETTINGS_ENV)
    client = snapshots.make_client(settings)
    key = f"integration-test-{uuid.uuid4().hex[:8]}"
    yield settings, client, key
    for layer in snapshots.LAYERS:
        listing = client.list_objects_v2(Bucket=settings.bucket, Prefix=f"{layer}/{key}/")
        for obj in listing.get("Contents", []):
            client.delete_object(Bucket=settings.bucket, Key=obj["Key"])


def test_round_trip_against_the_local_server(live):
    settings, client, key = live
    name = f"events_clean_{key}.json"
    data = b'[{"event_id": "synthetic-1"}]'
    snapshots.write_snapshot("clean", key, {name: data}, settings, client)
    assert snapshots.read_snapshot("clean", key, settings, client) == {name: data}
    assert key in snapshots.list_snapshots("clean", settings, client)


def test_the_bucket_refuses_requests_without_a_signature(live):
    """Private means: an anonymous list, read or write is refused (403)."""
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.exceptions import ClientError

    settings, client, key = live
    name = f"events_clean_{key}.json"
    snapshots.write_snapshot("clean", key, {name: b"[]"}, settings, client)

    anonymous = boto3.client("s3", endpoint_url=settings.endpoint_url, region_name=settings.region,
                             config=Config(signature_version=UNSIGNED, s3={"addressing_style": "path"}))
    attempts = {
        "list the bucket": lambda: anonymous.list_objects_v2(Bucket=settings.bucket),
        "read an object": lambda: anonymous.get_object(Bucket=settings.bucket, Key=f"clean/{key}/{name}"),
        "write an object": lambda: anonymous.put_object(Bucket=settings.bucket, Key=f"clean/{key}/x.json", Body=b"x"),
    }
    for what, attempt in attempts.items():
        with pytest.raises(ClientError) as info:
            attempt()
        assert info.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403, f"anonymous request to {what}"
