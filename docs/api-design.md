# Memphis Events Stats API — design

A small, read-only FastAPI service over the PostgreSQL star schema loaded by
`load.py` (see `schema-design.md`). It is a **stats API for a dashboard**, not a
full event API. It never talks to Contentful and never cleans data; it trusts the
warehouse.

- Stack: FastAPI + Uvicorn, psycopg2 only (no ORM), Pydantic response models.
- Only `GET` endpoints and only `SELECT` queries. All SQL is parameterized (`%s`);
  user input is never formatted into SQL.
- Local only. CORS is **not** enabled (see Limitations).

Run from the project root (after filling the `API_DB_*` variables in `.env`):

```bash
uvicorn api.main:app --reload
```

Interactive docs: `http://127.0.0.1:8000/docs`.

## Files

| File | Purpose |
|---|---|
| `api/main.py` | Routes (thin) and parameter validation |
| `api/db.py` | Connection dependency and all SQL |
| `api/models.py` | Pydantic response models |
| `sql/create_api_user.sql` | Read-only role (run manually in pgAdmin as `postgres`) |
| `.env.example` | Variable names only; real values live in `.env` (git-ignored) |

## Event shape

Used wherever an event is returned. `group_name` is always present and is `null`
when the event has no group.

```json
{
  "event_id": "1B261qVLINLZfoEmNohyR6",
  "event_name": "Vista Data x Epicenter: Working with Claude Cowork",
  "date": "2026-12-02",
  "event_type": "In-Person",
  "event_category": "Workshop",
  "group_name": "Epicenter Memphis"
}
```

"No group" in the warehouse means `fact_events.group_id = 29` ("Random Group",
`dim_group.is_catch_all = true`). The API returns `null` for that group and
excludes it from group trending. No time or RSVP fields are exposed. The description
is returned only by `GET /events/{event_id}`.

Every row in `fact_events` is served, including any with `is_active = false`
(events that disappeared from the latest extract). Today all rows are active.

## Pagination

Event lists return 100 events per page (fixed). `page` starts at 1. Responses are
`{page, page_size, total, items}`. Order is newest `date` first, with `event_id`
descending as a tie-breaker so pages are stable. A page past the end returns an
empty `items` list with the real `total`.

## Endpoints

### `GET /events?month=YYYY-MM&category=<name>&page=1`

Paginated event list. Both filters are optional and can be combined.

- `month` must match `YYYY-MM` (month 01–12) or the API returns **422**.
- `category` is a case-insensitive exact match on the category name. An unknown
  category returns an empty page (200), not an error.
- `page` must be ≥ 1 (else 422).

`GET /events?month=2026-11&category=networking` (real data, truncated):

```json
{
  "page": 1,
  "page_size": 100,
  "total": 9,
  "items": [
    {
      "event_id": "1nCtk1qSR0NCr3YV8efxxi",
      "event_name": "Memphis AI Meetup: Free Weekly AI Conversations",
      "date": "2026-11-17",
      "event_type": "In-Person",
      "event_category": "Networking",
      "group_name": "Memphis AI Meetup Group"
    }
  ]
}
```

### `GET /events/search?q=&group=&category=&month=&limit=10`

Search for the MCP server (see `mcp-server.md`). All parameters are optional and
combine with AND. Newest first, same event shape and ordering as `/events`.

- `q`: event name or description contains (case-insensitive), 1–100 characters. `%`
  and `_` are treated as plain characters. A description match can be a passing
  mention. Email addresses are ignored when matching.
- `group`: group name contains (case-insensitive), 1–100 characters. The catch-all
  "Random Group" is never matched by name.
- `category`: case-insensitive exact match, 1–50 characters.
- `month`: `YYYY-MM`, same rule as `/events`.
- `limit`: 1–25 (default 10); outside the range → **422**. There is no paging.

Returns `{total, limit, items}`: `total` counts every match, `items` holds at most
`limit` events. Declared before `/events/{event_id}` so `search` is not read as an
event id.

### `GET /events/{event_id}`

One event in the event shape (see above) plus `description`, which is `null` when the
event has none. **404** `{"detail": "Event not found"}` if the id does not exist.

Some descriptions contain contact emails, so the API replaces each one with
`[email removed]`. This catches the usual `name@domain.tld` form only. Spelled-out
addresses, phone numbers and people's names are **not** removed, so keep the API
local. Lists and search never return the description (search only matches against
it), and the MCP server cannot call this endpoint.

### `GET /stats/events-per-month`

Events per month in chronological order, as `{month, event_count}`. Months with
zero events between the first and last event month are included so a chart has no
gaps. Months are derived from `event_date`. Not paginated.

```json
[
  {"month": "2025-09", "event_count": 15},
  {"month": "2025-10", "event_count": 42},
  {"month": "2025-11", "event_count": 27},
  "... 2026-12 has 1 event ..."
]
```

### `GET /stats/ai-events-per-month`

Per month, in chronological order: `{month, event_count, ai_count, ai_share,
ai_keyword_only_count, has_upcoming_events}`. Same month series as
`/stats/events-per-month` (first to last event month, zero-event months included).

An event is an **AI event** if its category is `AI` **or** its **name** contains one
of these as a whole word, case-insensitively: `AI`, `LLM(s)`, `GPT`, `machine
learning`, `artificial intelligence`, `agent`, `agents`, `agentic`, `AgentCamp`,
`Copilot`, `RAG`, `NotebookLM`, `Gemini`, `Claude`, `Foundry`. An event that matches
both is counted once. Matching happens at query time (`AI_KEYWORD_PATTERN` in
`api/db.py`, Postgres `\m ... \M` word boundaries, passed as a parameter); nothing is
stored. Whole words keep "ai" out of "maintain", "email" and "training". The
description is **not** searched: it mentions AI in passing too often (a mock-interview
event's description mentions "AI engineers"), so including it adds false positives.

- `ai_share` is `ai_count / event_count` as a fraction 0-1 (4 decimals), `null` when
  the month has no events. The field is always present.
- `ai_keyword_only_count` is the part of `ai_count` outside the AI category.
- `has_upcoming_events` is true when the month has an event on or after today
  (Memphis local time), so its counts are provisional. The first month is not flagged
  although it starts partway through (the data begins on 5 Sep 2025).

```json
[
  {"month": "2026-04", "event_count": 45, "ai_count": 14, "ai_share": 0.3111,
   "ai_keyword_only_count": 9, "has_upcoming_events": false},
  {"month": "2026-12", "event_count": 19, "ai_count": 6, "ai_share": 0.3158,
   "ai_keyword_only_count": 2, "has_upcoming_events": true}
]
```

(Real data as of 2026-12-03: 107 of 469 events are AI events, 64 of them by keyword
only.) The AI category alone understates AI: 39 of its 43 events are one group, and
none were filed in it from 2025-11 to 2026-02, although AI-titled events exist then.

### `GET /stats/security-events-per-month`

`{months, other_group_count, top_other_group}`. `months` uses the same month series as
`/stats/events-per-month`, each `{month, memsec_count, other_count, has_upcoming_events}`.

- **MemSec** (`memsec_count`): every event of the MemSec group, whatever its name.
- **Everyone else** (`other_count`): any other event whose **name** contains one of
  these as a whole word, case-insensitively: `security`, `secure`, `securing`,
  `cybersecurity`, `cyber`, `infosec`, `hacked`, `hacker(s)`, `hacking`, `capture the
  flag`, `CTF`, `phishing`, `cryptography`, `privacy`, `ransomware`. Descriptions are
  not searched, and `hackathon` does not match.
- `other_group_count` and `top_other_group` describe the non-MemSec groups behind
  `other_count`, so the dashboard can show when one recurring series drives the total.
  Events with no group count in `other_count` but are not a group.

The rule lives in `api/db.py` (`SECURITY_KEYWORD_PATTERN`) and runs at query time.
No dbt mart mirrors this endpoint, so the parity test does not cover it.

### `GET /stats/events-per-category`

All-time event count per category, highest first (ties by name). No window, so it
always covers every event, unlike `/trending/categories`. Categories with no
events are included with 0. Not paginated.

```json
[
  {"event_category": "Networking", "event_count": 221},
  {"event_category": "Tech Talk", "event_count": 100},
  {"event_category": "Workshop", "event_count": 44},
  "... 4 more categories, down to AI with 43 ..."
]
```

### `GET /stats/events-per-hour`

Events by local start hour (`hour` 0–23, the Memphis wall-clock time stored in
`fact_events.event_time`). Events with no time (`NULL`) and events at the `23:59`
placeholder time are excluded from `items`; their counts are reported so a
dashboard can say so. Hours between the first and last hour that has events are
included with 0, so a chart has no gaps.

`events_with_time = events_total - excluded_no_time - excluded_placeholder`.

```json
{
  "events_total": 440,
  "events_with_time": 440,
  "excluded_no_time": 0,
  "excluded_placeholder": 0,
  "items": [
    {"hour": 7, "event_count": 3},
    {"hour": 8, "event_count": 17},
    "... hours 9–19 ...",
    {"hour": 18, "event_count": 87},
    {"hour": 20, "event_count": 1}
  ]
}
```

(Real data as of 2026-11-15: 14 hours, 07:00 to 20:00; busiest hour is 18:00 with
87 events.)

### `GET /trending/groups?days=90&limit=10`

Groups ranked by number of events in the window, highest first (ties broken by
group name). Events with no group are excluded from `items`.
`events_with_group` against `events_in_window` shows how much of the window the
group data covers.

`days` 1–730 (default 90), `limit` 1–50 (default 10); outside the range → 422.

```json
{
  "window_days": 90,
  "events_in_window": 87,
  "events_with_group": 85,
  "items": [
    {"group_name": "Memphis AI Meetup Group", "event_count": 15},
    {"group_name": "Epicenter Memphis", "event_count": 9},
    {"group_name": "Midsouth Makers", "event_count": 8}
  ]
}
```

(Real response as of 2026-11-14; `items` truncated to 3 of 10 here.)

### `GET /trending/categories?days=90&limit=10`

Same idea by category.

```json
{
  "window_days": 30,
  "events_in_window": 35,
  "items": [
    {"event_category": "Networking", "event_count": 15},
    {"event_category": "Tech Talk", "event_count": 12},
    {"event_category": "Workshop", "event_count": 3}
  ]
}
```

(`GET /trending/categories?days=30&limit=3`, real data.)

### `GET /health`

Runs `SELECT 1`. Returns `{"status": "ok", "database": "reachable"}`, or **503**
`{"detail": "Database unavailable"}` if the database cannot be reached.

## Trending definition

"What organizers are focused on" is measured by counting events per group or
category inside a recent window. The window is every event whose `event_date` is
**on or after (today − `days`)**, where *today* is the current date in Memphis
local time (`America/Chicago`). There is no upper bound, so **upcoming events are
included**. It counts events, not attendance.

## Database access

- One short-lived psycopg2 connection per request, via a FastAPI dependency in
  `api/db.py`. The session is read-only and the connection is always closed in a
  `finally` block. A 10 s statement timeout guards against runaway queries.
  Chosen for simplicity: local, low traffic, nothing to leak or pool. A connection
  pool is an easy swap if traffic ever needs it.
- If the database is unreachable or the credentials are rejected, the API returns
  a clean **503** and logs only the exception type, never connection details.
- Settings come from `.env`: `API_DB_HOST`, `API_DB_PORT`, `API_DB_NAME`,
  `API_DB_USER`, `API_DB_PASSWORD` (names listed in `.env.example`).

## Read-only database user

The API does not use the loader's `DATABASE_URL`. `sql/create_api_user.sql`
creates the role `api_reader` with `CONNECT` on the database, `USAGE` on schema
`public`, and `SELECT` only on `fact_events`, `dim_event_type`,
`dim_event_category` and `dim_group`. It has no write privileges and no access to
`dim_date`. The script is **never run by the API or any pipeline script**: it is
run manually in pgAdmin as the `postgres` user, after replacing the `CHANGE_ME`
password placeholder. Even if the API had a bug, the database would refuse writes.

## Limitations

- The API serves whatever `load.py` last loaded; it does not refresh anything.
  Events removed from Contentful stay (flagged `is_active = false`) and are still
  returned.
- Group data is partly missing: 40 of 440 events (9.1%) sit in the "Random Group"
  catch-all and show `group_name: null`. Group trending ignores them; use
  `events_with_group` vs `events_in_window` to see coverage.
- No RSVP or attendance data exists in the warehouse, so none is served and
  "trending" means number of events only.
- Only a few fields per event are returned; there is no time on individual events, and
  the description comes only from `GET /events/{event_id}` (it is never used by the
  AI-event match).
- "AI event" is a name-keyword heuristic on top of an inconsistently applied category;
  it can miss AI events whose name uses a term not on the list and can match a
  non-AI event that happens to use one. Time of day is only available aggregated, via
  `/stats/events-per-hour`.
- The trending endpoints are windowed (`days` max 730). Today 730 days reaches back
  before the first event, but from about 2027-09 it will start cutting off the
  oldest events; use `/stats/events-per-category` for all-time category totals.
- CORS is not enabled. A browser dashboard served from a different origin (another
  port, e.g. `localhost:3000` or `5173`) would be blocked by the browser until
  `CORSMiddleware` is added with that origin allowed. A server-side dashboard or
  `curl` is unaffected.
- No authentication, rate limiting or HTTPS; local use only.
