"""Decide whether one message is a usable event. No Kafka and no database here.

Order: JSON -> schema -> load.build_event (the Friday rules) -> known group -> key matches.
Anything that fails goes to the dead-letter topic with the reason.
"""

import json
from pathlib import Path
from typing import Optional

from jsonschema import Draft202012Validator

import load

SCHEMA_FILE = Path(__file__).with_name("event.schema.json")
_VALIDATOR = Draft202012Validator(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))
MAX_REASON = 300  # a reason can quote the bad value, which may be a long description


class Rejected(Exception):
    """This message can never be loaded. The text says why."""


def _reject(reason: str) -> Rejected:
    return Rejected(reason[:MAX_REASON])


def _no_constants(name: str):
    raise ValueError(f"{name} is not valid JSON")


def check(key: Optional[bytes], value: Optional[bytes], known_groups: set[int]) -> load.Event:
    """Return the typed event, or raise Rejected."""
    if value is None:
        raise _reject("empty message")
    try:
        row = json.loads(value.decode("utf-8"), parse_constant=_no_constants)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _reject(f"not valid JSON: {exc}") from None

    error = next(iter(_VALIDATOR.iter_errors(row)), None)
    if error is not None:
        where = ".".join(str(p) for p in error.absolute_path) or "message"
        raise _reject(f"schema: {where}: {error.message}")
    if any(isinstance(v, str) and "\x00" in v for v in row.values()):
        raise _reject("text contains a NUL character, which Postgres cannot store")

    try:
        event = load.build_event(row)
    except (ValueError, TypeError, OverflowError) as exc:
        raise _reject(str(exc)) from None

    if event.group_id not in known_groups:
        raise _reject(f"group_id {event.group_id} is not in groups.json")
    if key is None or key.decode("utf-8", errors="replace") != event.event_id:
        raise _reject("message key does not equal event_id")
    return event
