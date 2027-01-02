"""GET /events/{event_id} returns the description with email addresses removed.

No database is needed: the query helpers are replaced with stand-ins.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from api import db as api_db
from api.main import app

ROW = {
    "event_id": "abc123",
    "event_name": "Working with AI",
    "date": date(2026, 12, 2),
    "event_type": "In-Person",
    "event_category": "Workshop",
    "group_name": "901AI",
}


@pytest.fixture
def client():
    def fake_conn():
        yield object()

    app.dependency_overrides[api_db.get_conn] = fake_conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def returns(monkeypatch, row):
    """Make the single-row query return `row`, and record the SQL it was given."""
    seen = []

    def fake_fetch_one(conn, sql, params=()):
        seen.append((sql, params))
        return row

    monkeypatch.setattr(api_db, "_fetch_one", fake_fetch_one)
    return seen


def test_one_event_includes_its_description(client, monkeypatch):
    seen = returns(monkeypatch, {**ROW, "description": "Learn to use AI safely."})

    response = client.get("/events/abc123")

    assert response.status_code == 200
    assert response.json() == {**ROW, "date": "2026-12-02", "description": "Learn to use AI safely."}
    sql, params = seen[0]
    assert "f.description" in sql and params == ("abc123",)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Write jane@example.com today", "Write [email removed] today"),
        ("JANE.DOE+events@Mail.Example.ORG.", "[email removed]."),
        ("a_b@ex-ample.co.uk or c@d.io", "[email removed] or [email removed]"),
        ("(mailto:jane@example.com)", "(mailto:[email removed])"),
        ("Follow @memphisai. Doors open @ 6pm.", "Follow @memphisai. Doors open @ 6pm."),
    ],
)
def test_emails_are_removed(client, monkeypatch, text, expected):
    returns(monkeypatch, {**ROW, "description": text})

    assert client.get("/events/abc123").json()["description"] == expected


@pytest.mark.parametrize("text", [None, ""])
def test_missing_description_is_null(client, monkeypatch, text):
    returns(monkeypatch, {**ROW, "description": text})

    response = client.get("/events/abc123")

    assert response.status_code == 200
    assert response.json()["description"] is None


def test_unknown_event_is_still_not_found(client, monkeypatch):
    returns(monkeypatch, None)

    response = client.get("/events/nope")

    assert response.status_code == 404
    assert response.json() == {"detail": "Event not found"}


def test_lists_and_search_never_carry_descriptions(client, monkeypatch):
    rows = [{**ROW, "description": "Write jane@example.com"}]
    monkeypatch.setattr(api_db, "list_events", lambda *args: (1, rows))
    monkeypatch.setattr(api_db, "search_events", lambda *args: (1, rows))

    for path in ("/events", "/events/search"):
        assert "description" not in client.get(path).json()["items"][0]
    assert "f.description" not in api_db.EVENT_SELECT
