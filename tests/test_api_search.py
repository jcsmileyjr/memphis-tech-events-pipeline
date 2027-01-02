"""GET /events/search: parameter validation, routing, read-only behaviour, and the SQL itself.

The first group needs no database (FastAPI TestClient, query function replaced). The
`db` group runs against the throwaway Postgres schema described in conftest.py.
"""

import pytest
from fastapi.testclient import TestClient

import load
from api import db as api_db
from api.main import app


@pytest.fixture
def web(monkeypatch):
    """TestClient whose database dependency is a stand-in; records what search_events was called with."""

    def fake_conn():
        yield object()

    app.dependency_overrides[api_db.get_conn] = fake_conn
    calls = []

    def fake_search(conn, q, group, category, month, limit):
        calls.append({"q": q, "group": group, "category": category, "month": month, "limit": limit})
        return 0, []

    monkeypatch.setattr(api_db, "search_events", fake_search)
    yield TestClient(app), calls
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# No database
# ---------------------------------------------------------------------------

def test_search_defaults_and_empty_result(web):
    client, calls = web

    response = client.get("/events/search")

    assert response.status_code == 200
    assert response.json() == {"total": 0, "limit": 10, "items": []}
    assert calls == [{"q": None, "group": None, "category": None, "month": None, "limit": 10}]


def test_search_passes_filters_through(web):
    client, calls = web

    client.get("/events/search", params={"q": "python", "group": "memphis", "category": "Workshop", "month": "2026-11", "limit": 25})

    assert calls == [{"q": "python", "group": "memphis", "category": "Workshop", "month": "2026-11", "limit": 25}]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 26},
        {"limit": 1000},
        {"limit": "x"},
        {"month": "2026-13"},
        {"month": "2026-1"},
        {"q": ""},
        {"q": "x" * 101},
        {"group": "g" * 101},
        {"category": "c" * 51},
    ],
)
def test_search_rejects_bad_parameters_with_422_and_never_queries(web, params):
    client, calls = web

    assert client.get("/events/search", params=params).status_code == 422
    assert calls == []


def test_search_route_wins_over_the_event_id_route(web, monkeypatch):
    client, calls = web
    monkeypatch.setattr(api_db, "get_event", lambda conn, event_id: None)

    assert client.get("/events/search").status_code == 200 and len(calls) == 1
    # a real id still goes to get_event (404 here because the fake finds nothing)
    response = client.get("/events/abc123")
    assert response.status_code == 404
    assert response.json() == {"detail": "Event not found"}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_search_accepts_get_only(web, method):
    client, calls = web

    assert getattr(client, method)("/events/search").status_code == 405
    assert calls == []


def test_existing_event_list_validation_is_unchanged(web, monkeypatch):
    client, _ = web
    monkeypatch.setattr(api_db, "list_events", lambda conn, month, category, page: (0, []))

    assert client.get("/events?month=2026-13").status_code == 422
    assert client.get("/events?page=0").status_code == 422
    assert client.get("/events").json() == {"page": 1, "page_size": 100, "total": 0, "items": []}


def test_like_wildcards_are_escaped():
    assert api_db.escape_like(r"50%_off\now") == r"50\%\_off\\now"
    assert api_db.escape_like("plain") == "plain"


# ---------------------------------------------------------------------------
# Throwaway Postgres (skipped unless TEST_DATABASE_URL is set, like test_load_db.py)
# ---------------------------------------------------------------------------

@pytest.fixture
def loaded(db, small_events, write_snapshot):
    events, present = load.read_events(write_snapshot(small_events))
    load.load(events, present, load.read_groups())
    return db


def search(db, **kwargs):
    args = {"q": None, "group": None, "category": None, "month": None, "limit": 10}
    args.update(kwargs)
    with db() as conn:
        return api_db.search_events(conn, **args)


@pytest.mark.db
def test_sql_name_search_is_case_insensitive_substring_newest_first(loaded):
    total, rows = search(loaded, q="fixture EVENT")

    assert total == 5
    dates = [r["date"] for r in rows]
    assert dates == sorted(dates, reverse=True)
    assert set(rows[0]) == {"event_id", "event_name", "date", "event_type", "event_category", "group_name"}


def set_description(db, event_id, text):
    with db() as conn, conn.cursor() as cur:
        cur.execute("UPDATE fact_events SET description = %s WHERE event_id = %s", (text, event_id))
        assert cur.rowcount == 1


@pytest.mark.db
def test_sql_search_also_matches_the_description_without_returning_it(loaded):
    set_description(loaded, "fixture-evt-1", "Includes a Capture The Flag round.")

    total, rows = search(loaded, q="capture the flag")

    assert total == 1
    assert [r["event_id"] for r in rows] == ["fixture-evt-1"]
    assert "description" not in rows[0]


@pytest.mark.db
def test_sql_description_match_still_combines_with_the_other_filters(loaded):
    set_description(loaded, "fixture-evt-1", "zebrafish")

    assert search(loaded, q="zebrafish", month="2026-10")[0] == 1
    assert search(loaded, q="zebrafish", month="2020-01") == (0, [])


@pytest.mark.db
@pytest.mark.parametrize("q", ["jane.doe", "example.org", "@", "jane.doe@example.org"])
def test_sql_search_cannot_match_an_email_address_in_a_description(loaded, q):
    set_description(loaded, "fixture-evt-1", "Questions? Write jane.doe@example.org today.")

    assert search(loaded, q=q) == (0, [])
    assert search(loaded, q="questions")[0] == 1


@pytest.mark.db
def test_sql_limit_caps_rows_but_total_is_the_full_count(loaded):
    total, rows = search(loaded, q="fixture", limit=2)

    assert total == 5
    assert len(rows) == 2


@pytest.mark.db
def test_sql_wildcards_in_the_search_text_are_literal(loaded):
    assert search(loaded, q="%")[0] == 0
    assert search(loaded, q="_")[0] == 0
    assert search(loaded, q="Fixture Event _")[0] == 0


@pytest.mark.db
def test_sql_injection_text_is_just_text(loaded):
    total, rows = search(loaded, q="'; DROP TABLE fact_events; --")

    assert (total, rows) == (0, [])
    assert search(loaded, q="fixture")[0] == 5  # table still there


@pytest.mark.db
def test_sql_month_and_category_filters(loaded):
    assert search(loaded, month="2026-10")[0] == 5
    assert search(loaded, month="2020-01") == (0, [])
    total, rows = search(loaded, category="networking")
    assert total >= 1 and all(r["event_category"] == "Networking" for r in rows)


@pytest.mark.db
def test_sql_ungrouped_events_show_null_group_and_the_catch_all_is_not_searchable(loaded):
    total, rows = search(loaded, q="Fixture Event 3")

    assert total == 1 and rows[0]["group_name"] is None
    assert search(loaded, group="random")[0] == 0  # the catch-all name is hidden


@pytest.mark.db
def test_sql_group_search_matches_a_group_name_fragment(loaded):
    with loaded() as conn, conn.cursor() as cur:
        cur.execute("SELECT group_name FROM dim_group WHERE group_id = 9")
        name = cur.fetchone()[0]

    total, rows = search(loaded, group=name[:4].lower())

    assert total >= 1
    assert "fixture-evt-1" in {r["event_id"] for r in rows}
