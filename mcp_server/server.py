"""The three read-only tools. Validation and row limits live here.

Every tool returns plain JSON (a dict) and a `notes` string that says what the numbers
mean. Bad input raises ValueError, which the MCP layer reports to the AI client as a
tool error. Nothing here can write: data only arrives through mcp_server.client.get_json.
"""

import re
from typing import Annotated, Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, Strict

from mcp_server import client

DEFAULT_LIMIT = 10
MAX_LIMIT = 25
MAX_MONTHS = 36
MAX_DAYS = 730
MAX_TEXT = 100
MAX_CATEGORY = 50

TEXT_PATTERN = re.compile(r"[A-Za-z0-9 '.&+#,:/()-]+")
MONTH_PATTERN = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
TEXT_RULE = "letters, digits, spaces and - ' . & + # , : / ( )"

mcp = FastMCP(
    "memphis-events",
    instructions=(
        "Read-only questions about Memphis tech community events: search events, count events per "
        "month, and rank groups by number of events in a recent window. There is no RSVP, "
        "attendance or engagement data, and about 9% of events have no group."
    ),
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


# ---------------------------------------------------------------------------
# Validation helpers (each raises ValueError with a short, plain sentence)
# ---------------------------------------------------------------------------

def _text(name: str, value: Any, max_len: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text.")
    value = value.strip()
    if not value:
        raise ValueError(f"{name} must not be empty (leave it out to skip this filter).")
    if len(value) > max_len:
        raise ValueError(f"{name} must be at most {max_len} characters.")
    if not TEXT_PATTERN.fullmatch(value):
        raise ValueError(f"{name} may only contain {TEXT_RULE}.")
    return value


def _month(name: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not MONTH_PATTERN.fullmatch(value):
        raise ValueError(f"{name} must look like 2026-11 (YYYY-MM, month 01 to 12).")
    return value


def _whole_number(name: str, value: Any, low: int, high: Optional[int]) -> int:
    """A real int (not bool, float or text) within [low, high]; high=None means no upper bound check."""
    ok = isinstance(value, int) and not isinstance(value, bool) and value >= low and (high is None or value <= high)
    if not ok:
        upper = f" to {high}" if high is not None else " or more"
        raise ValueError(f"{name} must be a whole number from {low}{upper}.")
    return value


def _limit(value: Any) -> tuple[int, bool]:
    """Return (limit to use, whether it was capped). Too big is capped; too small or not a number is an error."""
    number = _whole_number("limit", value, 1, None)
    return min(number, MAX_LIMIT), number > MAX_LIMIT


def _fetch(path: str, params: dict) -> Any:
    try:
        return client.get_json(path, params)
    except client.ApiUnavailable as exc:
        raise ValueError(str(exc)) from None


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def search_events(
    query: Annotated[Optional[str], Field(description="Text in the event name or description (case-insensitive substring), max 100 characters")] = None,
    group: Annotated[Optional[str], Field(description="Words in the group name (case-insensitive substring), max 100 characters")] = None,
    category: Annotated[Optional[str], Field(description="Exact category name, case-insensitive, e.g. Networking, Workshop, Tech Talk")] = None,
    month: Annotated[Optional[str], Field(description="Only events in this month, format YYYY-MM")] = None,
    limit: Annotated[int, Strict(), Field(description="Rows to return, default 10, maximum 25 (larger values are capped)")] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Search or list Memphis tech events, newest first. All filters are optional and combine with AND.

    Returns total_matches, the rows (event_id, event_name, date, event_type, event_category,
    group_name which is null when the event has no group), and whether the list was truncated.
    """
    q = _text("query", query, MAX_TEXT)
    g = _text("group", group, MAX_TEXT)
    c = _text("category", category, MAX_CATEGORY)
    m = _month("month", month)
    applied, capped = _limit(limit)

    params: dict[str, Any] = {"limit": applied}
    for key, value in (("q", q), ("group", g), ("category", c), ("month", m)):
        if value is not None:
            params[key] = value

    payload = _fetch("/events/search", params)
    try:
        total = int(payload["total"])
        items = list(payload["items"])[:applied]
    except (KeyError, TypeError, ValueError):
        raise ValueError("The events API returned an unexpected response.") from None

    returned = len(items)
    truncated = total > returned
    if total == 0:
        notes = "No events matched these filters."
    elif truncated:
        notes = (
            f"Showing {returned} of {total} matching events, newest first. "
            f"Narrow the filters, or raise limit (maximum {MAX_LIMIT}), to see others."
        )
    else:
        notes = f"Showing all {_plural(returned, 'matching event')}, newest first."
    if capped:
        notes += f" The requested limit was capped at {MAX_LIMIT}."

    return {
        "total_matches": total,
        "returned": returned,
        "truncated": truncated,
        "limit_applied": applied,
        "items": items,
        "notes": notes,
    }


@mcp.tool(annotations=READ_ONLY)
def events_per_month(
    start_month: Annotated[Optional[str], Field(description="First month to include, YYYY-MM")] = None,
    end_month: Annotated[Optional[str], Field(description="Last month to include, YYYY-MM")] = None,
) -> dict[str, Any]:
    """Number of events per calendar month, oldest first, including months with zero events.

    Covers every month from the first to the last event in the data. At most the most recent
    36 months are returned.
    """
    start = _month("start_month", start_month)
    end = _month("end_month", end_month)
    if start and end and start > end:
        raise ValueError("start_month must not be after end_month.")

    payload = _fetch("/stats/events-per-month", {})
    try:
        rows = [{"month": str(r["month"]), "event_count": int(r["event_count"])} for r in payload]
    except (KeyError, TypeError, ValueError):
        raise ValueError("The events API returned an unexpected response.") from None

    rows = [r for r in rows if (not start or r["month"] >= start) and (not end or r["month"] <= end)]
    available = len(rows)
    rows = rows[-MAX_MONTHS:]
    truncated = available > len(rows)

    notes = "Events per calendar month; months with no events show 0. The latest month can include upcoming events."
    if truncated:
        notes += f" Showing the most recent {MAX_MONTHS} of {available} months; use start_month and end_month to see others."
    elif not rows:
        notes = "No months fall in this range."

    return {"returned": len(rows), "truncated": truncated, "items": rows, "notes": notes}


@mcp.tool(annotations=READ_ONLY)
def trending_groups(
    days: Annotated[int, Strict(), Field(description="Window length in days, 1 to 730, default 90")] = 90,
    limit: Annotated[int, Strict(), Field(description="Groups to return, default 10, maximum 25 (larger values are capped)")] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Groups ranked by how many events they have in the last N days (upcoming events included).

    This counts events only. It is not based on RSVPs, attendance or engagement, which the data
    does not contain. Events with no group are not ranked; events_with_group versus
    events_in_window shows how much of the window has group data.
    """
    window = _whole_number("days", days, 1, MAX_DAYS)
    applied, capped = _limit(limit)

    payload = _fetch("/trending/groups", {"days": window, "limit": applied})
    try:
        window_days = int(payload["window_days"])
        in_window = int(payload["events_in_window"])
        with_group = int(payload["events_with_group"])
        items = [
            {"group_name": str(r["group_name"]), "event_count": int(r["event_count"])}
            for r in list(payload["items"])[:applied]
        ]
    except (KeyError, TypeError, ValueError):
        raise ValueError("The events API returned an unexpected response.") from None

    if items:
        notes = (
            f"{with_group} of the {in_window} events in this window have a group; events with no group are not ranked."
        )
    else:
        notes = f"No events with a group fall in the last {window_days} days."
    if capped:
        notes += f" The requested limit was capped at {MAX_LIMIT}."

    return {
        "window_days": window_days,
        "events_in_window": in_window,
        "events_with_group": with_group,
        "returned": len(items),
        "limit_applied": applied,
        "items": items,
        "basis": (
            f"Ranked by number of events in the last {window_days} days (including upcoming events). "
            "Not based on RSVPs, attendance or engagement."
        ),
        "notes": notes,
    }
