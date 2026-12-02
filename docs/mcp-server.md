# Memphis Events MCP server — design and demo

A small, **read-only** [MCP](https://modelcontextprotocol.io) server that lets an AI
assistant ask questions about the Memphis tech events data. It runs locally over
**stdio**, started by the AI client on demand. It has no hosting, no auth and no
remote transport (see Future work).

## How it works

```
AI client  --stdio-->  python -m mcp_server  --HTTP GET-->  uvicorn api.main:app  --SELECT-->  Postgres
```

- The server calls the existing read-only stats API over HTTP. It has **no database
  driver and no database credentials** and never reads `.env`.
- The only setting is `MCP_API_BASE_URL` (default `http://127.0.0.1:8000`). It must
  be an address on this computer; anything else is refused.
- Stack: the official `mcp` Python SDK (`FastMCP`), pinned in `requirements.txt`.

## Tools

All three are annotated `readOnlyHint: true`. Every result has a `notes` string.

| Tool | Inputs | Result |
|---|---|---|
| `search_events` | `query`, `group` (text, max 100), `category` (text, max 50), `month` (`YYYY-MM`), `limit` (1–25, default 10) | `total_matches`, `returned`, `truncated`, `limit_applied`, `items` (event id, name, date, type, category, group or null) |
| `events_per_month` | `start_month`, `end_month` (`YYYY-MM`) | `returned`, `truncated`, `items` (`month`, `event_count`), zero months included |
| `trending_groups` | `days` (1–730, default 90), `limit` (1–25, default 10) | `window_days`, `events_in_window`, `events_with_group`, `returned`, `items` (`group_name`, `event_count`), `basis` |

**"Trending" means number of events** in the last N days (upcoming events included).
It is **not** based on RSVPs, attendance or engagement: that data does not exist in
the warehouse. About 9% of events have no group; they are not ranked, and
`events_with_group` against `events_in_window` shows the coverage.

## Limits and validation

- `limit` above 25 is **capped at 25** (not rejected) and the `notes` say so.
  `events_per_month` returns at most the most recent 36 months. Results say
  `truncated: true` when there is more.
- Text inputs: trimmed, 1–100 characters (category 50), only letters, digits, spaces
  and `- ' . & + # , : / ( )`. `%`, `_`, backslashes and control characters are
  rejected. Months must be `YYYY-MM` with month 01–12. Numbers must be real whole
  numbers (not text, decimals or booleans). `days` outside 1–730 is rejected.
- Bad input comes back to the AI client as a tool error with one plain sentence.
  If the API is down the message is "The events API is unavailable. Is it running?",
  with no host, port, URL or stack trace.
- Arguments a tool does not declare are ignored by the SDK; they never reach the API.

## Why there is no write path

1. `mcp_server/` imports no database library and no repo code that can write, and
   never reads a database variable.
2. Its one HTTP function sends **GET only**, to three allowlisted paths, with no
   redirects and a loopback-only host.
3. The API behind it uses the `SELECT`-only role `api_reader` in a read-only session
   (`sql/create_api_user.sql`, `api/db.py`).
4. Tests fail if this changes: `tests/test_mcp_readonly.py` scans the package for
   write-capable code, requires exactly the three read-only tools, and records every
   HTTP method the tools use.

## Run it

1. In `.env`, fill the `API_DB_*` values (see `.env.example`).
2. Start the API from the project root:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn api.main:app
   ```

3. Register the server. Either create a `.mcp.json` file in the repo root (use your
   own full paths; it is machine-specific, so do not commit it):

   ```json
   {
     "mcpServers": {
       "memphis-events": {
         "command": "C:\\path\\to\\repo\\.venv\\Scripts\\python.exe",
         "args": ["-m", "mcp_server"],
         "cwd": "C:\\path\\to\\repo"
       }
     }
   }
   ```

   or, if the `claude` command-line tool is installed, run this from the repo root:

   ```powershell
   claude mcp add memphis-events -- C:\path\to\repo\.venv\Scripts\python.exe -m mcp_server
   ```

   Start a new session in the repo folder so the client reads it, and approve the
   server when asked. The client starts and stops the server itself.

4. Ask a question, for example: *Which Memphis tech groups hosted the most events in
   the last 60 days, and how many events were there per month this year? Say how much
   of the data has a group.*

## Tests

```powershell
python -m pytest tests/test_mcp_tools.py tests/test_mcp_readonly.py tests/test_mcp_no_secrets.py tests/test_api_search.py
```

They use no database, network or secrets, except the `db`-marked search tests in
`tests/test_api_search.py`, which use the throwaway local Postgres like the loader
tests (skipped unless `TEST_DATABASE_URL` is set). `tests/test_mcp_no_secrets.py`
scans the MCP files and docs for credentials and checks that no `.env` is tracked.

## Future work (not built)

Hosting the server remotely, authentication, a remote transport (HTTP/SSE), rate
limiting, and richer search (date ranges, event details).
