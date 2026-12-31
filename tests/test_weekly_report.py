"""orchestration/weekly_report.py (Ticket B4). The bucket is mocked (moto): nothing real is read or written."""

from datetime import date, datetime

import pytest

# The pipeline Docker test image has no orchestration folder.
report = pytest.importorskip("orchestration.weekly_report")

boto3 = pytest.importorskip("boto3")
mock_aws = pytest.importorskip("moto").mock_aws

MONDAY, SUNDAY = date(2026, 12, 21), date(2026, 12, 27)


def event(event_id="e1", name="Python meetup", group="Code Crew", **changes):
    row = {"event_id": event_id, "event_date": date(2026, 12, 22), "event_time": "18:00:00", "event_name": name,
           "event_type": "In-Person", "event_category": "Networking", "group_name": group,
           "is_active": True, "is_ai": False}
    return {**row, **changes}


@pytest.fixture
def client():
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="reports")
        yield s3


def keys(client):
    return [o["Key"] for o in client.list_objects_v2(Bucket="reports").get("Contents", [])]


def write(client, events):
    report.write_report(client, "reports", report.object_key(MONDAY, SUNDAY),
                        report.build_report(events, MONDAY, SUNDAY))


@pytest.mark.parametrize("changes", [
    {"name": "RSVP to jane.doe+x@example.co.uk"},
    {"name": "Write jane [at] example [dot] com"},
    {"name": "Write jane (at) example.com"},
    {"group": "host@example.org"},
    {"event_category": "a@b.io"},
])
def test_an_email_address_fails_the_report_and_writes_nothing(client, changes):
    row = event(**{"name": changes.get("name", "Python meetup"), "group": changes.get("group", "Code Crew")})
    row.update({k: v for k, v in changes.items() if k not in ("name", "group")})
    with pytest.raises(report.EmailFound) as failure:
        write(client, [event("ok"), row])
    assert keys(client) == []
    assert "example" not in str(failure.value) and "b.io" not in str(failure.value)   # it goes to logs


@pytest.mark.parametrize("name", [
    "Meet @ Crosstown. Bring a laptop", "AI@Work", "Follow @memphistech", "Look at example.com (at 6)",
])
def test_ordinary_names_are_not_mistaken_for_email(name):
    report.check_no_email(name)


def test_the_same_week_twice_is_one_file_with_the_newer_content(client):
    write(client, [event()])
    write(client, [event(), event("e2", "Data night")])
    assert keys(client) == ["weekly-summary/2026-12-21_to_2026-12-27.md"]
    body = client.get_object(Bucket="reports", Key=keys(client)[0])["Body"].read().decode("utf-8")
    assert "**Events:** 2" in body and "Data night" in body


@pytest.mark.parametrize("as_of, monday", [
    ("2026-12-31T19:38:55+00:00", date(2026, 12, 21)),   # a Thursday
    ("2027-01-04T10:00:00-06:00", date(2026, 12, 28)),   # the Monday run covers the week just ended
    ("2027-01-03T23:30:00-06:00", date(2026, 12, 21)),   # Sunday night: this week is not over
    ("2027-01-04T05:30:00+00:00", date(2026, 12, 21)),   # already Monday in UTC, still Sunday in Memphis
])
def test_a_week_is_the_last_full_monday_to_sunday_in_memphis(as_of, monday):
    start, end = report.week_for(datetime.fromisoformat(as_of))
    assert start == monday and (end - start).days == 6 and start.weekday() == 0


def test_as_of_without_a_time_zone_is_refused():
    with pytest.raises(ValueError):
        report.week_for(datetime(2027, 1, 4, 10))


def test_contents_counts_coverage_and_removed_events():
    text = report.build_report([
        event("a", "LLM night", is_ai=True, event_category="AI"),
        event("b", "Open | mic", group=None, event_time="23:59:00"),
        event("c", "Removed", is_active=False),
    ], MONDAY, SUNDAY)
    assert "**Events:** 2" in text and "**AI events:** 1" in text
    assert text.count("1 of 2 events had a named group") == 2   # beside the group counts and the group column
    assert "Open \\| mic" in text and "Time not listed" in text and "6:00 PM" in text
    assert "Removed" not in text


def test_an_empty_week_still_makes_a_report():
    assert "**Events:** 0" in report.build_report([], MONDAY, SUNDAY)


def test_the_report_login_is_its_own_with_no_fallback():
    with pytest.raises(SystemExit) as failure:
        report.bucket_settings({"SNAPSHOT_S3_ACCESS_KEY_ID": "x", "SNAPSHOT_S3_SECRET_ACCESS_KEY": "y"})
    assert "REPORT_S3_ACCESS_KEY_ID" in str(failure.value)
