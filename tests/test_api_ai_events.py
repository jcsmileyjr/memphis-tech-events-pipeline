"""GET /stats/ai-events-per-month: the route, and the SQL that decides what an "AI event" is.

The first group needs no database (FastAPI TestClient, query function replaced). The
`db` group runs against the throwaway Postgres schema described in conftest.py.
"""

import pytest
from fastapi.testclient import TestClient

import load
from api import db as api_db
from api.main import app


# ---------------------------------------------------------------------------
# No database
# ---------------------------------------------------------------------------

@pytest.fixture
def web(monkeypatch):
    def fake_conn():
        yield object()

    app.dependency_overrides[api_db.get_conn] = fake_conn
    rows = [
        {"month": "2026-08", "event_count": 4, "ai_count": 1, "ai_share": 0.25,
         "ai_keyword_only_count": 1, "has_upcoming_events": False},
        {"month": "2026-09", "event_count": 0, "ai_count": 0, "ai_share": None,
         "ai_keyword_only_count": 0, "has_upcoming_events": False},
    ]
    monkeypatch.setattr(api_db, "ai_events_per_month", lambda conn: rows)
    yield TestClient(app), rows
    app.dependency_overrides.clear()


def test_route_returns_rows_with_a_null_share_for_an_empty_month(web):
    client, rows = web

    response = client.get("/stats/ai-events-per-month")

    assert response.status_code == 200
    assert response.json() == rows
    assert response.json()[1]["ai_share"] is None  # present and null, not omitted


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_route_accepts_get_only(web, method):
    client, _ = web

    assert getattr(client, method)("/stats/ai-events-per-month").status_code == 405


# ---------------------------------------------------------------------------
# Throwaway Postgres (skipped unless TEST_DATABASE_URL is set, like test_load_db.py)
# ---------------------------------------------------------------------------

def ev(event_id, name, category, day, description=None):
    return {
        "event_id": event_id,
        "created_at": "2026-01-01T12:00:00.000Z",
        "updated_at": "2026-01-02T12:00:00.000Z",
        "name": name,
        "date": day,
        "time": "18:00",
        "event_type": "In-Person",
        "event_category": category,
        "group_id": None,
        "description": description,
        "short_intro": None,
    }


@pytest.fixture
def ai_months(db, write_snapshot):
    """Load the given event rows into the throwaway schema, return the endpoint rows by month."""

    def _run(rows):
        events, present = load.read_events(write_snapshot(rows))
        load.load(events, present, load.read_groups())
        with db() as conn:
            return {r["month"]: r for r in api_db.ai_events_per_month(conn)}

    return _run


@pytest.mark.db
def test_sql_category_ai_counts_even_without_a_keyword(ai_months):
    months = ai_months([
        ev("a1", "Weekly Conversations", "AI", "2026-08-03"),
        ev("a2", "Fixture Social", "Networking", "2026-08-04"),
    ])

    assert months["2026-08"]["event_count"] == 2
    assert months["2026-08"]["ai_count"] == 1
    assert months["2026-08"]["ai_keyword_only_count"] == 0
    assert months["2026-08"]["ai_share"] == 0.5


@pytest.mark.db
def test_sql_keyword_in_the_name_counts_under_other_categories(ai_months):
    months = ai_months([
        ev("k1", "Intro to LLMs", "Tech Talk", "2026-08-03"),
        ev("k2", "Working with Claude Cowork", "Workshop", "2026-08-04"),
        ev("k3", "Fixture Social", "Networking", "2026-08-05"),
    ])

    assert months["2026-08"]["ai_count"] == 2
    assert months["2026-08"]["ai_keyword_only_count"] == 2
    assert months["2026-08"]["ai_share"] == pytest.approx(0.6667)


@pytest.mark.db
def test_sql_keywords_match_whole_words_only(ai_months):
    no_match = [
        "Maintain Your Email Training",
        "Gain a Chain of Available Details",
        "Sustainable Daily Cocktails",
        "Fixture Event Against the Rain",
    ]
    match = [
        "AI Readiness Webinar",
        "Agentic Systems",
        "GMITC: LLMs in Practice",
        "GitHub Copilot Dev Days",
        "Building a RAG Pipeline",
        "Intro to Machine Learning",
        "Artificial Intelligence for Owners",
        "Creating with Gemini Canvas",
        "Microsoft Foundry",
        "Memphis AgentCamp",
        "NotebookLM Fundamentals",
        "Getting Started with GPT",
    ]
    rows = [ev(f"n{i}", n, "Tech Talk", "2026-08-10") for i, n in enumerate(no_match)]
    rows += [ev(f"y{i}", n, "Tech Talk", "2026-09-10") for i, n in enumerate(match)]

    months = ai_months(rows)

    assert months["2026-08"]["ai_count"] == 0
    assert months["2026-09"]["ai_count"] == len(match)


@pytest.mark.db
def test_sql_description_is_not_searched(ai_months):
    months = ai_months([
        ev("d1", "Code School Mock Interviews", "Tech Talk", "2026-08-03",
           description="entry level fullstack and AI engineers"),
    ])

    assert months["2026-08"]["ai_count"] == 0


@pytest.mark.db
def test_sql_event_matching_category_and_keyword_counts_once(ai_months):
    months = ai_months([
        ev("b1", "AI Meetup: Free Weekly AI Conversations", "AI", "2026-08-03"),
        ev("b2", "Fixture Social", "Networking", "2026-08-04"),
    ])

    assert months["2026-08"]["event_count"] == 2
    assert months["2026-08"]["ai_count"] == 1
    assert months["2026-08"]["ai_keyword_only_count"] == 0  # it is in the category


@pytest.mark.db
def test_sql_zero_event_month_has_a_null_share_and_no_upcoming(ai_months):
    months = ai_months([
        ev("z1", "AI Meetup", "AI", "2026-08-03"),
        ev("z2", "Fixture Social", "Networking", "2026-10-03"),
    ])

    assert list(months) == ["2026-08", "2026-09", "2026-10"]  # no gap in the series
    assert months["2026-09"] == {
        "month": "2026-09", "event_count": 0, "ai_count": 0, "ai_share": None,
        "ai_keyword_only_count": 0, "has_upcoming_events": False,
    }


@pytest.mark.db
def test_sql_has_upcoming_events_only_for_months_with_future_dates(ai_months):
    months = ai_months([
        ev("p1", "AI Meetup", "AI", "2026-08-03"),
        ev("p2", "AI Meetup", "AI", "2099-06-03"),
    ])

    assert months["2026-08"]["has_upcoming_events"] is False
    assert months["2099-06"]["has_upcoming_events"] is True
