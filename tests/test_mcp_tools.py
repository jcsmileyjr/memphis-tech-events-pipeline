"""Tool inputs, outputs and limits for the read-only MCP server (mcp_server/).

No database, no network, no secrets: the single HTTP function (mcp_server.client.get_json)
is replaced by a fake that records what the tools ask for.
"""

import asyncio

import pytest

from mcp_server import client, server
from mcp_server.client import ApiUnavailable


class FakeApi:
    """Stands in for client.get_json. responses maps an API path to a payload or an exception."""

    def __init__(self):
        self.responses: dict = {}
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        result = self.responses[path]
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi()
    monkeypatch.setattr(client, "get_json", fake)
    return fake


def event(n: int, group="Memphis AI Meetup Group") -> dict:
    return {
        "event_id": f"evt-{n}",
        "event_name": f"Event {n}",
        "date": "2026-11-01",
        "event_type": "In-Person",
        "event_category": "Networking",
        "group_name": group,
    }


def search_payload(total: int, items: list[dict], limit: int = 10) -> dict:
    return {"total": total, "limit": limit, "items": items}


# ---------------------------------------------------------------------------
# search_events
# ---------------------------------------------------------------------------

def test_search_events_passes_every_filter_and_shapes_the_result(api):
    api.responses["/events/search"] = search_payload(1, [event(1)], limit=5)

    result = server.search_events(query="ai meetup", group="memphis", category="Networking", month="2026-11", limit=5)

    assert api.calls == [
        (
            "/events/search",
            {"q": "ai meetup", "group": "memphis", "category": "Networking", "month": "2026-11", "limit": 5},
        )
    ]
    assert result["total_matches"] == 1
    assert result["returned"] == 1
    assert result["truncated"] is False
    assert result["limit_applied"] == 5
    assert result["items"] == [event(1)]
    assert "notes" in result


def test_search_events_with_no_filters_uses_the_default_limit_and_sends_only_limit(api):
    api.responses["/events/search"] = search_payload(0, [])

    server.search_events()

    assert api.calls == [("/events/search", {"limit": 10})]


def test_search_events_strips_whitespace(api):
    api.responses["/events/search"] = search_payload(0, [])

    server.search_events(query="  python  ")

    assert api.calls[0][1]["q"] == "python"


def test_search_events_empty_result(api):
    api.responses["/events/search"] = search_payload(0, [])

    result = server.search_events(query="nothing matches this")

    assert result["total_matches"] == 0
    assert result["returned"] == 0
    assert result["items"] == []
    assert result["truncated"] is False
    assert "no events" in result["notes"].lower()


def test_search_events_reports_truncation_when_more_matches_exist(api):
    api.responses["/events/search"] = search_payload(80, [event(i) for i in range(10)])

    result = server.search_events()

    assert result["returned"] == 10
    assert result["total_matches"] == 80
    assert result["truncated"] is True
    assert "80" in result["notes"]


def test_search_events_limit_above_the_maximum_is_clamped_and_says_so(api):
    api.responses["/events/search"] = search_payload(300, [event(i) for i in range(25)], limit=25)

    result = server.search_events(limit=500)

    assert api.calls[0][1]["limit"] == server.MAX_LIMIT == 25
    assert result["limit_applied"] == 25
    assert "capped" in result["notes"].lower()


def test_search_events_never_returns_more_rows_than_the_limit_even_if_the_api_does(api):
    api.responses["/events/search"] = search_payload(40, [event(i) for i in range(40)])

    result = server.search_events(limit=3)

    assert len(result["items"]) == 3
    assert result["returned"] == 3
    assert result["truncated"] is True


@pytest.mark.parametrize("limit", [0, -1, True, False, 2.5, "10"])
def test_search_events_rejects_a_bad_limit(api, limit):
    with pytest.raises(ValueError, match="limit"):
        server.search_events(limit=limit)
    assert api.calls == []


@pytest.mark.parametrize(
    "field, value, expected_word",
    [
        ("query", "", "query"),
        ("query", "    ", "query"),
        ("query", "x" * 101, "100"),
        ("query", "50% off", "query"),
        ("query", "under_score", "query"),
        ("query", "back\\slash", "query"),
        ("query", "bell\x07", "query"),
        ("query", "null\x00byte", "query"),
        ("query", "line\nbreak", "query"),
        ("query", "'; DROP TABLE fact_events; --", "query"),
        ("group", "", "group"),
        ("group", "g" * 101, "100"),
        ("group", "<script>", "group"),
        ("category", "c" * 51, "50"),
        ("category", "a;b", "category"),
        ("month", "2026-13", "month"),
        ("month", "2026-00", "month"),
        ("month", "2026-1", "month"),
        ("month", "202611", "month"),
        ("month", "November", "month"),
        ("month", "2026-11-01", "month"),
    ],
)
def test_search_events_rejects_bad_text_and_month_inputs(api, field, value, expected_word):
    with pytest.raises(ValueError, match=expected_word):
        server.search_events(**{field: value})
    assert api.calls == [], "bad input must never reach the API"


def test_search_events_accepts_ordinary_punctuation(api):
    api.responses["/events/search"] = search_payload(0, [])

    server.search_events(query="AI & ML: C++ / C# (intro), it's-fine.")

    assert api.calls


def test_search_events_api_down_gives_a_plain_error_without_connection_details(api):
    api.responses["/events/search"] = ApiUnavailable("The events API is unavailable. Is it running?")

    with pytest.raises(ValueError) as excinfo:
        server.search_events()

    message = str(excinfo.value)
    assert "unavailable" in message
    assert "127.0.0.1" not in message and "http" not in message.lower()


# ---------------------------------------------------------------------------
# events_per_month
# ---------------------------------------------------------------------------

def months(first_year: int, count: int) -> list[dict]:
    """count consecutive months starting at first_year-01."""
    out = []
    for i in range(count):
        year, month = first_year + i // 12, i % 12 + 1
        out.append({"month": f"{year}-{month:02d}", "event_count": i})
    return out


def test_events_per_month_returns_all_months_when_unfiltered(api):
    api.responses["/stats/events-per-month"] = months(2026, 5)

    result = server.events_per_month()

    assert api.calls == [("/stats/events-per-month", {})]
    assert [m["month"] for m in result["items"]] == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
    assert result["returned"] == 5
    assert result["truncated"] is False
    assert "notes" in result


def test_events_per_month_filters_by_range_inclusive(api):
    api.responses["/stats/events-per-month"] = months(2026, 12)

    result = server.events_per_month(start_month="2026-03", end_month="2026-05")

    assert [m["month"] for m in result["items"]] == ["2026-03", "2026-04", "2026-05"]


def test_events_per_month_open_ended_ranges(api):
    api.responses["/stats/events-per-month"] = months(2026, 6)

    assert [m["month"] for m in server.events_per_month(start_month="2026-05")["items"]] == ["2026-05", "2026-06"]
    assert [m["month"] for m in server.events_per_month(end_month="2026-02")["items"]] == ["2026-01", "2026-02"]


def test_events_per_month_caps_at_36_most_recent_months(api):
    api.responses["/stats/events-per-month"] = months(2020, 48)  # 2020-01 .. 2023-12

    result = server.events_per_month()

    assert server.MAX_MONTHS == 36
    assert result["returned"] == 36
    assert result["truncated"] is True
    assert result["items"][0]["month"] == "2021-01"
    assert result["items"][-1]["month"] == "2023-12"
    assert "36" in result["notes"]


def test_events_per_month_empty_range(api):
    api.responses["/stats/events-per-month"] = months(2026, 3)

    result = server.events_per_month(start_month="2030-01")

    assert result["items"] == []
    assert result["returned"] == 0
    assert result["truncated"] is False


def test_events_per_month_empty_warehouse(api):
    api.responses["/stats/events-per-month"] = []

    result = server.events_per_month()

    assert result["items"] == [] and result["returned"] == 0


@pytest.mark.parametrize("field", ["start_month", "end_month"])
@pytest.mark.parametrize("value", ["2026-13", "2026-1", "202611", "", "last year", 202611])
def test_events_per_month_rejects_bad_months(api, field, value):
    with pytest.raises(ValueError, match=field):
        server.events_per_month(**{field: value})
    assert api.calls == []


def test_events_per_month_rejects_start_after_end(api):
    with pytest.raises(ValueError, match="start_month"):
        server.events_per_month(start_month="2026-06", end_month="2026-01")
    assert api.calls == []


def test_events_per_month_api_down(api):
    api.responses["/stats/events-per-month"] = ApiUnavailable("The events API is unavailable. Is it running?")

    with pytest.raises(ValueError, match="unavailable"):
        server.events_per_month()


# ---------------------------------------------------------------------------
# trending_groups
# ---------------------------------------------------------------------------

def trending_payload(items, days=90, in_window=87, with_group=85) -> dict:
    return {"window_days": days, "events_in_window": in_window, "events_with_group": with_group, "items": items}


GROUPS = [{"group_name": f"Group {i}", "event_count": 30 - i} for i in range(30)]


def test_trending_groups_defaults_and_shape(api):
    api.responses["/trending/groups"] = trending_payload(GROUPS[:3])

    result = server.trending_groups()

    assert api.calls == [("/trending/groups", {"days": 90, "limit": 10})]
    assert result["window_days"] == 90
    assert result["events_in_window"] == 87
    assert result["events_with_group"] == 85
    assert result["items"] == GROUPS[:3]
    assert result["returned"] == 3


def test_trending_groups_states_the_ranking_basis_and_never_claims_rsvp_ranking(api):
    api.responses["/trending/groups"] = trending_payload(GROUPS[:2], days=60)

    result = server.trending_groups(days=60, limit=2)

    basis = result["basis"].lower()
    assert "number of events" in basis
    assert "60 days" in basis
    assert "upcoming" in basis
    assert "not based on rsvp" in basis
    assert "attendance" in basis and "engagement" in basis
    # the only ranking field is a count of events
    assert set(result["items"][0]) == {"group_name", "event_count"}


def test_trending_groups_limit_above_the_maximum_is_clamped_and_says_so(api):
    api.responses["/trending/groups"] = trending_payload(GROUPS[:25])

    result = server.trending_groups(limit=50)

    assert api.calls[0][1]["limit"] == 25
    assert result["limit_applied"] == 25
    assert "capped" in result["notes"].lower()


def test_trending_groups_never_returns_more_rows_than_the_limit_even_if_the_api_does(api):
    api.responses["/trending/groups"] = trending_payload(GROUPS)

    result = server.trending_groups(limit=4)

    assert len(result["items"]) == 4


def test_trending_groups_empty_window(api):
    api.responses["/trending/groups"] = trending_payload([], days=1, in_window=0, with_group=0)

    result = server.trending_groups(days=1)

    assert result["items"] == []
    assert result["returned"] == 0
    assert result["events_in_window"] == 0
    assert "no" in result["notes"].lower()


@pytest.mark.parametrize("days", [0, -5, 731, 10_000, True, 1.5, "90"])
def test_trending_groups_rejects_bad_days(api, days):
    with pytest.raises(ValueError, match="days"):
        server.trending_groups(days=days)
    assert api.calls == []


@pytest.mark.parametrize("limit", [0, -1, True, 2.5, "10"])
def test_trending_groups_rejects_bad_limit(api, limit):
    with pytest.raises(ValueError, match="limit"):
        server.trending_groups(limit=limit)
    assert api.calls == []


def test_trending_groups_accepts_the_boundaries(api):
    api.responses["/trending/groups"] = trending_payload([])

    server.trending_groups(days=1, limit=1)
    server.trending_groups(days=730, limit=25)

    assert [c[1] for c in api.calls] == [{"days": 1, "limit": 1}, {"days": 730, "limit": 25}]


def test_trending_groups_api_down(api):
    api.responses["/trending/groups"] = ApiUnavailable("The events API is unavailable. Is it running?")

    with pytest.raises(ValueError, match="unavailable"):
        server.trending_groups()


# ---------------------------------------------------------------------------
# Through the real MCP protocol (in-memory client <-> server, no process, no network)
# ---------------------------------------------------------------------------

def run_with_session(coro_fn):
    from mcp.shared.memory import create_connected_server_and_client_session

    async def runner():
        async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
            return await coro_fn(session)

    return asyncio.run(runner())


def test_protocol_lists_exactly_the_three_tools_with_schemas():
    tools = run_with_session(lambda s: s.list_tools()).tools

    assert {t.name for t in tools} == {"search_events", "events_per_month", "trending_groups"}
    by_name = {t.name: t for t in tools}
    assert set(by_name["search_events"].inputSchema["properties"]) == {"query", "group", "category", "month", "limit"}
    assert set(by_name["trending_groups"].inputSchema["properties"]) == {"days", "limit"}
    assert set(by_name["events_per_month"].inputSchema["properties"]) == {"start_month", "end_month"}


def test_protocol_valid_call_returns_structured_data(api):
    api.responses["/trending/groups"] = trending_payload(GROUPS[:2])

    result = run_with_session(lambda s: s.call_tool("trending_groups", {"days": 30, "limit": 2}))

    assert result.isError is False
    assert api.calls == [("/trending/groups", {"days": 30, "limit": 2})]
    assert result.structuredContent["window_days"] == 90  # echoes what the (fake) API returned
    assert result.structuredContent["returned"] == 2


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("search_events", {"month": "2026-13"}),
        ("search_events", {"query": "50%"}),
        ("search_events", {"limit": True}),
        ("search_events", {"limit": "lots"}),
        ("events_per_month", {"start_month": "soon"}),
        ("trending_groups", {"days": 9999}),
        ("trending_groups", {"days": True}),
    ],
)
def test_protocol_bad_input_is_a_tool_error_not_a_crash(api, tool, arguments):
    result = run_with_session(lambda s: s.call_tool(tool, arguments))

    assert result.isError is True
    assert api.calls == []
    text = " ".join(block.text for block in result.content if hasattr(block, "text"))
    assert text
    assert "Traceback" not in text and "127.0.0.1" not in text


def test_protocol_unknown_arguments_are_ignored_and_change_nothing(api):
    """FastMCP drops fields a tool does not declare. They never reach the API call."""
    api.responses["/trending/groups"] = trending_payload([])

    result = run_with_session(lambda s: s.call_tool("trending_groups", {"unknown_field": "x; DROP TABLE"}))

    assert result.isError is False
    assert api.calls == [("/trending/groups", {"days": 90, "limit": 10})]


def test_protocol_api_down_is_a_tool_error(api):
    api.responses["/events/search"] = ApiUnavailable("The events API is unavailable. Is it running?")

    result = run_with_session(lambda s: s.call_tool("search_events", {}))

    assert result.isError is True
    assert "unavailable" in result.content[0].text
