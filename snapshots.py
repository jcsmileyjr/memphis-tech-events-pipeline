"""
snapshots.py -- dated, verified copies of the pipeline's raw and clean files in an
S3-compatible bucket. Write, read and list; nothing else.

Snapshots use the S3 API for portability. This project's cloud target is GCP
(see B1 and B5). MinIO is the local stand-in; a Google Cloud Storage bucket can be
reached through its S3 interoperability endpoint with no code change.

PRIVACY: the raw and clean files contain contact emails taken from event descriptions.
The bucket must be private. Nothing in this module logs file contents, credentials or
secret keys, and the manifest holds only names, sizes and checksums.

Key layout (one "snapshot" = one layer on one day):

    raw/2026-12-12/events_2026-12-12.json          untouched extract output
    raw/2026-12-12/manifest.json
    clean/2026-12-12/events_clean_2026-12-12.json  transform output
    clean/2026-12-12/manifest.json

The <key> used by `load.py --snapshot <key>` is the date part ("2026-12-12").

Rules:
  * OPTIONAL. With SNAPSHOT_S3_BUCKET unset, try_write_snapshot logs one INFO line and
    returns. It never raises, so it can never fail a normal pipeline run.
  * NEVER SILENTLY OVERWRITTEN. A snapshot whose manifest already exists is skipped
    unless SNAPSHOT_ALLOW_OVERWRITE=true.
  * The manifest is written LAST, so a manifest means the snapshot is complete. A read
    checks every file's size and SHA-256 against it.

Settings (environment variables, or a .env file; see .env.example):
    SNAPSHOT_S3_BUCKET             bucket name; leaving it unset turns snapshots off
    SNAPSHOT_S3_ENDPOINT_URL       any S3-compatible endpoint (MinIO locally, the GCS
                                   interoperability endpoint later). Required for MinIO.
                                   Leave unset only for a native S3 bucket.
    SNAPSHOT_S3_ACCESS_KEY_ID      access key
    SNAPSHOT_S3_SECRET_ACCESS_KEY  secret key
    SNAPSHOT_S3_REGION             default us-east-1
    SNAPSHOT_ALLOW_OVERWRITE       default false

The names start with SNAPSHOT_S3_ on purpose: boto3 also reads AWS_* variables, and a
leftover AWS login on someone's machine must never be used by accident.
"""

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Optional

log = logging.getLogger("snapshots")

ENV_BUCKET = "SNAPSHOT_S3_BUCKET"
ENV_ENDPOINT = "SNAPSHOT_S3_ENDPOINT_URL"
ENV_ACCESS_KEY = "SNAPSHOT_S3_ACCESS_KEY_ID"
ENV_SECRET_KEY = "SNAPSHOT_S3_SECRET_ACCESS_KEY"
ENV_REGION = "SNAPSHOT_S3_REGION"
ENV_OVERWRITE = "SNAPSHOT_ALLOW_OVERWRITE"
DEFAULT_REGION = "us-east-1"

LAYERS = ("raw", "clean")
MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1

_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DATE_IN_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})\.json$")


class SnapshotError(Exception):
    """Base class. The message is always safe to print (no secrets, no file contents)."""


class SnapshotConfigError(SnapshotError):
    """Snapshot settings are missing."""


class SnapshotNotFound(SnapshotError):
    """No complete snapshot with that key."""


class SnapshotExists(SnapshotError):
    """A complete snapshot with that key already exists and overwriting is not allowed."""


class SnapshotIntegrityError(SnapshotError):
    """A stored file does not match its manifest."""


@dataclass(frozen=True)
class Settings:
    bucket: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    endpoint_url: Optional[str] = None
    region: str = DEFAULT_REGION
    allow_overwrite: bool = False


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _load_env_file() -> None:
    """Read .env into os.environ (extract.py and load.py do the same). Tests replace this."""
    from dotenv import load_dotenv

    load_dotenv()


def _clean(value: Optional[str]) -> str:
    return (value or "").strip()


def is_configured(environ: Optional[Mapping[str, str]] = None) -> bool:
    """True when SNAPSHOT_S3_BUCKET is set (credentials are checked separately)."""
    if environ is None:
        _load_env_file()
        environ = os.environ
    return bool(_clean(environ.get(ENV_BUCKET)))


def load_settings(environ: Optional[Mapping[str, str]] = None) -> Settings:
    """Settings from the environment. Raises SnapshotConfigError naming what is missing."""
    if environ is None:
        _load_env_file()
        environ = os.environ

    missing = [name for name in (ENV_BUCKET, ENV_ACCESS_KEY, ENV_SECRET_KEY) if not _clean(environ.get(name))]
    if missing:
        raise SnapshotConfigError(
            f"Snapshot settings are missing: {', '.join(missing)}. "
            "Set them in the environment or in .env (see .env.example)."
        )
    return Settings(
        bucket=_clean(environ.get(ENV_BUCKET)),
        access_key_id=_clean(environ.get(ENV_ACCESS_KEY)),
        secret_access_key=_clean(environ.get(ENV_SECRET_KEY)),
        endpoint_url=_clean(environ.get(ENV_ENDPOINT)) or None,
        region=_clean(environ.get(ENV_REGION)) or DEFAULT_REGION,
        allow_overwrite=_clean(environ.get(ENV_OVERWRITE)).lower() in ("1", "true", "yes"),
    )


def make_client(settings: Settings):
    """A boto3 S3 client for any S3-compatible endpoint. boto3 is imported here, not at the top,
    so a missing boto3 can only ever affect snapshots, never the rest of the pipeline."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.endpoint_url,
        aws_access_key_id=settings.access_key_id,
        aws_secret_access_key=settings.secret_access_key,
        region_name=settings.region,
        config=Config(
            # Path-style URLs (endpoint/bucket/key) work on MinIO, S3 and GCS alike.
            s3={"addressing_style": "path"},
            # Newer boto3 adds checksum headers to every upload by default; the GCS
            # interoperability endpoint and older S3-compatible servers reject them.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            # A dead endpoint must fail in seconds, not stall the weekly run.
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


# ---------------------------------------------------------------------------
# Keys and manifests
# ---------------------------------------------------------------------------

def check_layer_and_key(layer: str, key: str) -> None:
    if layer not in LAYERS:
        raise ValueError(f"layer must be one of {LAYERS}, not {layer!r}")
    if not _KEY_PATTERN.match(key or "") or ".." in key:
        raise SnapshotError(
            f"Invalid snapshot key {key!r}. Use the date of the snapshot, for example 2026-12-12."
        )


def key_from_filename(path: Path) -> str:
    """'events_clean_2026-12-12.json' -> '2026-12-12' (the date the local file was written)."""
    match = _DATE_IN_NAME.search(Path(path).name)
    if not match:
        raise SnapshotError(f"Cannot find a YYYY-MM-DD date in the file name {Path(path).name!r}")
    return match.group(1)


def clean_filename(key: str) -> str:
    return f"events_clean_{key}.json"


def _object_key(layer: str, key: str, name: str) -> str:
    return f"{layer}/{key}/{name}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_manifest(layer: str, key: str, files: Mapping[str, bytes]) -> dict:
    """Names, sizes and checksums only. Never any event content."""
    manifest = {
        "schema_version": MANIFEST_VERSION,
        "layer": layer,
        "key": key,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": [
            {"name": name, "size": len(data), "sha256": sha256_hex(data)}
            for name, data in sorted(files.items())
        ],
    }
    if layer == "clean" and len(files) == 1:
        try:
            rows = json.loads(next(iter(files.values())))
            if isinstance(rows, list):
                manifest["row_count"] = len(rows)
        except ValueError:
            pass  # not JSON: the checksum still protects it
    return manifest


def _is_missing(exc: Exception) -> bool:
    from botocore.exceptions import ClientError

    if not isinstance(exc, ClientError):
        return False
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return code in ("404", "NoSuchKey", "NotFound")


def _get_bytes(client, bucket: str, object_key: str) -> bytes:
    return client.get_object(Bucket=bucket, Key=object_key)["Body"].read()


def _manifest_exists(client, bucket: str, layer: str, key: str) -> bool:
    try:
        client.head_object(Bucket=bucket, Key=_object_key(layer, key, MANIFEST_NAME))
        return True
    except Exception as exc:
        if _is_missing(exc):
            return False
        raise


# ---------------------------------------------------------------------------
# Write, list, read
# ---------------------------------------------------------------------------

def write_snapshot(layer: str, key: str, files: Mapping[str, bytes],
                   settings: Optional[Settings] = None, client=None) -> dict:
    """Upload `files` ({name: bytes}) and then the manifest. Returns the manifest.

    Raises SnapshotExists if a complete snapshot with this key is already there and
    overwriting is not allowed. The bytes are stored exactly as given.
    """
    check_layer_and_key(layer, key)
    if not files:
        raise SnapshotError("Nothing to write: no files given")
    for name in files:
        if "/" in name or name == MANIFEST_NAME:
            raise SnapshotError(f"Invalid file name for a snapshot: {name!r}")

    settings = settings or load_settings()
    client = client or make_client(settings)

    if _manifest_exists(client, settings.bucket, layer, key):
        if not settings.allow_overwrite:
            raise SnapshotExists(
                f"Snapshot {layer}/{key} already exists and was not changed "
                f"(set {ENV_OVERWRITE}=true to replace it)"
            )
        # Un-complete the old snapshot first, so a crash mid-overwrite never leaves a
        # manifest that describes files that are no longer there.
        client.delete_object(Bucket=settings.bucket, Key=_object_key(layer, key, MANIFEST_NAME))

    for name, data in files.items():
        client.put_object(Bucket=settings.bucket, Key=_object_key(layer, key, name),
                          Body=data, ContentType="application/json")

    manifest = build_manifest(layer, key, files)
    client.put_object(Bucket=settings.bucket, Key=_object_key(layer, key, MANIFEST_NAME),
                      Body=json.dumps(manifest, indent=2).encode("utf-8"), ContentType="application/json")
    return manifest


def list_snapshots(layer: str, settings: Optional[Settings] = None, client=None) -> list[str]:
    """Keys of the COMPLETE snapshots (those with a manifest) in a layer, oldest first."""
    check_layer_and_key(layer, "x")
    settings = settings or load_settings()
    client = client or make_client(settings)

    prefix = f"{layer}/"
    keys = set()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=settings.bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            parts = obj["Key"][len(prefix):].split("/")
            if len(parts) == 2 and parts[1] == MANIFEST_NAME:
                keys.add(parts[0])
    return sorted(keys)


def read_snapshot(layer: str, key: str, settings: Optional[Settings] = None, client=None) -> dict[str, bytes]:
    """Download a snapshot and verify every file against its manifest. Returns {name: bytes}.

    Raises SnapshotNotFound (listing the keys that do exist) or SnapshotIntegrityError.
    """
    check_layer_and_key(layer, key)
    settings = settings or load_settings()
    client = client or make_client(settings)

    try:
        manifest = json.loads(_get_bytes(client, settings.bucket, _object_key(layer, key, MANIFEST_NAME)))
    except Exception as exc:
        if not _is_missing(exc):
            raise
        available = list_snapshots(layer, settings, client)
        hint = f"Available keys: {', '.join(available[-10:])}" if available else "The bucket has no snapshots yet"
        raise SnapshotNotFound(f"No {layer} snapshot with key {key!r}. {hint}.") from None

    if (manifest.get("schema_version") != MANIFEST_VERSION or manifest.get("layer") != layer
            or manifest.get("key") != key or not manifest.get("files")):
        raise SnapshotIntegrityError(f"The manifest of {layer}/{key} is not valid for this snapshot")

    files: dict[str, bytes] = {}
    for entry in manifest["files"]:
        name = entry["name"]
        if "/" in name or name == MANIFEST_NAME:
            raise SnapshotIntegrityError(f"The manifest of {layer}/{key} lists an invalid file name")
        try:
            data = _get_bytes(client, settings.bucket, _object_key(layer, key, name))
        except Exception as exc:
            if _is_missing(exc):
                raise SnapshotIntegrityError(f"{layer}/{key}: file {name!r} is listed in the manifest but missing") from None
            raise
        if len(data) != entry["size"] or sha256_hex(data) != entry["sha256"]:
            raise SnapshotIntegrityError(f"{layer}/{key}: file {name!r} does not match its manifest checksum")
        files[name] = data
    return files


# ---------------------------------------------------------------------------
# Pipeline hook
# ---------------------------------------------------------------------------

def try_write_snapshot(layer: str, paths: list[Path]) -> bool:
    """Snapshot the given local files if snapshots are configured. NEVER raises.

    Called at the end of extract.py (raw) and transform.py (clean). Returns True only
    when a new snapshot was written. Every other outcome is one log line.
    """
    try:
        if not is_configured():
            log.info("Snapshots disabled: %s is not set (local files only)", ENV_BUCKET)
            return False

        settings = load_settings()
        key = key_from_filename(paths[0])
        files = {Path(p).name: Path(p).read_bytes() for p in paths}
        manifest = write_snapshot(layer, key, files, settings)
        log.info("Snapshot %s/%s written to bucket %r (%s file(s), %s bytes)", layer, key, settings.bucket,
                 len(manifest["files"]), sum(f["size"] for f in manifest["files"]))
        return True
    except SnapshotError as exc:
        log.warning("Snapshot not written, pipeline continues: %s", exc)
    except Exception as exc:  # network down, bad endpoint, denied: a snapshot must never fail the run
        detail = type(exc).__name__
        code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
        log.warning("Snapshot not written, pipeline continues: %s%s", detail, f" ({code})" if code else "")
    return False
