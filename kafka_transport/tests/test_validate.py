"""Row checks and settings guards. No Redpanda and no database needed."""

import json

import pytest

import load
from kafka_transport import compare, settings, validate
from kafka_transport.tests.conftest import make_rows

KNOWN = {g["id"] for g in load.read_groups(settings.GROUPS_FILE)}


def check(row: dict, key: str | None = None):
    key = row.get("event_id") if key is None else key
    return validate.check(str(key).encode(), json.dumps(row).encode(), KNOWN)


def test_fixture_rows_are_accepted():
    for row in make_rows(5):
        assert check(row).event_id == row["event_id"]


def test_blank_group_goes_to_the_catch_all_group():
    row = make_rows(1)[0] | {"group_id": None}
    assert check(row).group_id == load.CATCH_ALL_GROUP_ID


@pytest.mark.parametrize("change, reason", [
    ({"name": None}, "name"),
    ({"name": "   "}, "missing required"),
    ({"event_type": "Telepathy"}, "event_type"),
    ({"date": "next Tuesday"}, "isoformat"),
    ({"group_id": "nine"}, "group_id"),
    ({"group_id": 999999}, "groups.json"),
    ({"name": "a\x00b"}, "NUL"),
])
def test_bad_rows_are_rejected_with_a_reason(change, reason):
    with pytest.raises(validate.Rejected, match=reason):
        check(make_rows(1)[0] | change)


@pytest.mark.parametrize("value", [None, b"not json", b"\xff", b"[1, 2]", b'{"group_id": NaN}'])
def test_unreadable_messages_are_rejected(value):
    with pytest.raises(validate.Rejected):
        validate.check(b"x", value, KNOWN)


def test_key_must_equal_event_id():
    with pytest.raises(validate.Rejected, match="key"):
        check(make_rows(1)[0], key="someone-else")


@pytest.mark.parametrize("url", [
    "",
    "postgresql://u:p@db.example.supabase.co:5432/postgres",
    "postgresql://u:p@localhost:5432/db?host=example.com",
])
def test_only_local_postgres_is_allowed(url):
    with pytest.raises(settings.SettingsError):
        settings.check_local_postgres(url)


@pytest.mark.parametrize("name", ["star", "analytics", "star_kafkaX", "star_kafka.star"])
def test_only_this_experiments_datasets_are_allowed(name):
    with pytest.raises(settings.SettingsError):
        settings.check_dataset(name)


def test_fingerprint_ignores_row_order_but_not_content():
    assert compare.fingerprint([["a", 1], ["b", 2]]) == compare.fingerprint([["b", 2], ["a", 1]])
    assert compare.fingerprint([["a", 1]]) != compare.fingerprint([["a", 2]])
