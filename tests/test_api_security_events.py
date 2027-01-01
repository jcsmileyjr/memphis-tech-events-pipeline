"""GET /stats/security-events-per-month: the route, and the SQL that decides what counts.

Same two groups as test_api_ai_events.py: no database, then the throwaway Postgres schema.
"""

import pytest
from fastapi.testclient import TestClient

import load
from api import db as api_db
from api.main import app

MEMSEC = 22  # ids from data/reference/groups.json
CODE_CREW = 27
TECH_901 = 17


# ---------------------------------------------------------------------------
# No database
# ---------------------------------------------------------------------------

@pytest.fixture
def web(monkeypatch):
    def fake_conn():
        yield object()

    app.dependency_overrides[api_db.get_conn] = fake_conn
    body = {
        "months": [{"month": "2026-08", "memsec_count": 1, "other_count": 0, "has_upcoming_events": False}],
        "other_group_count": 0,
        "top_other_group": None,
    }
    monkeypatch.setattr(api_db, "security_events", lambda conn: body)
    yield TestClient(app), body
    app.dependency_overrides.clear()


def test_route_returns_a_null_top_group_when_there_is_none(web):
    client, body = web

    response = client.get("/stats/security-events-per-month")

    assert response.status_code == 200
    assert response.json() == body


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_route_accepts_get_only(web, method):
    client, _ = web

    assert getattr(client, method)("/stats/security-events-per-month").status_code == 405


# ---------------------------------------------------------------------------
# Throwaway Postgres (skipped unless TEST_DATABASE_URL is set)
# ---------------------------------------------------------------------------

def ev(event_id, name, day, group_id=None):
    return {
        "event_id": event_id,
        "created_at": "2026-01-01T12:00:00.000Z",
        "updated_at": "2026-01-02T12:00:00.000Z",
        "name": name,
        "date": day,
        "time": "18:00",
        "event_type": "In-Person",
        "event_category": "Tech Talk",
        "group_id": group_id,
        "description": "security",  # descriptions are never searched
        "short_intro": None,
    }


@pytest.fixture
def security(db, write_snapshot):
    """Load the given event rows into the throwaway schema and return the endpoint result."""

    def _run(rows):
        events, present = load.read_events(write_snapshot(rows))
        load.load(events, present, load.read_groups())
        with db() as conn:
            return api_db.security_events(conn)

    return _run


@pytest.mark.db
def test_sql_every_memsec_event_counts_and_only_once(security):
    result = security([
        ev("m1", "Reproducible Labs with NixOS", "2026-08-03", MEMSEC),
        ev("m2", "Cybersecurity Night", "2026-08-04", MEMSEC),
    ])

    assert result["months"][0]["memsec_count"] == 2
    assert result["months"][0]["other_count"] == 0
    assert result["other_group_count"] == 0
    assert result["top_other_group"] is None


@pytest.mark.db
def test_sql_keywords_match_whole_words_only(security):
    match = [
        "Secure by Design",
        "Securing Your Games",
        "Too Small To Be Hacked",
        "Capture the Flag",
        "Identity for Cybersecurity",
        "Ransomware Response",
    ]
    no_match = ["HACK Memphis Hackathon", "BioHackathon", "Securities Law Basics", "Fixture Social"]
    rows = [ev(f"y{i}", n, "2026-08-10") for i, n in enumerate(match)]
    rows += [ev(f"n{i}", n, "2026-09-10") for i, n in enumerate(no_match)]

    months = security(rows)["months"]

    assert [m["other_count"] for m in months] == [len(match), 0]


@pytest.mark.db
def test_sql_other_groups_ignore_memsec_and_the_catch_all(security):
    result = security([
        ev("o1", "Capture the Flag", "2026-08-03", CODE_CREW),
        ev("o2", "Capture the Flag", "2026-08-04", CODE_CREW),
        ev("o3", "Phishing 101", "2026-08-05", TECH_901),
        ev("o4", "Privacy Basics", "2026-08-06"),
        ev("o5", "CTF Night", "2026-08-07", MEMSEC),
    ])

    assert result["months"][0]["other_count"] == 4
    assert result["months"][0]["memsec_count"] == 1
    assert result["other_group_count"] == 2
    assert result["top_other_group"]["event_count"] == 2


@pytest.mark.db
def test_sql_zero_filled_months_and_upcoming_flag(security):
    months = security([
        ev("z1", "Cyber Night", "2026-08-03"),
        ev("z2", "Cyber Night", "2099-01-03"),
    ])["months"]

    assert months[0]["month"] == "2026-08"
    assert months[0]["has_upcoming_events"] is False
    assert months[1] == {"month": "2026-09", "memsec_count": 0, "other_count": 0, "has_upcoming_events": False}
    assert months[-1]["has_upcoming_events"] is True
