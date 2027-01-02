# Memphis Tech Events Data Platform

[![Tests](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/actions/workflows/tests.yml)
[![Weekly pipeline](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/actions/workflows/pipeline.yml/badge.svg)](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/actions/workflows/pipeline.yml)

An automated Python data pipeline that turns 480+ real event listings from the [Memphis Tech Scene](https://memphistechscene.com/) newsletter into a PostgreSQL warehouse every week, tested with dbt and served through a read-only API, dashboard and MCP server.

PostgreSQL remains the source of truth. To see how the design carries over to other tools, I ran the same dbt models on BigQuery and rebuilt the star schema in Databricks, checking results against Postgres. I also orchestrated a separate local copy with Airflow, leaving production untouched.

It answers questions such as when the local tech community meets, which groups are most active, whether AI events are growing, and whether security reaches beyond the MemSec cybersecurity group.

**Stack:** Python · SQL · PostgreSQL (Supabase) · dbt · BigQuery · Databricks · Airflow · GitHub Actions · Docker · FastAPI · Next.js

![The Memphis Tech Events dashboard: a total card and six charts, ending with security events per month, MemSec against everyone else](./dashboard.png)

## What it does

Event listings for the Memphis Tech Scene newsletter live in Contentful, a CMS built for publishing, not analysis. This project turns them into something you can query and chart:

- **Extracts** every event from the Contentful Content Delivery API into a dated raw snapshot.
- **Cleans** inconsistent values (spelling, casing, time formats) and validates group IDs against a reference list.
- **Loads** the result into a PostgreSQL star schema (hosted on Supabase) with re-runnable upserts.
- **Serves** summary statistics through a read-only FastAPI service.
- **Displays** the answers in a Next.js dashboard.
- **Exposes** the data to AI assistants through a read-only [MCP server](#mcp-server) (search events, events per month, trending groups).

The dashboard answers six questions: how many events happen per month, which categories dominate, which groups are most active, what time of day events usually start, whether AI is growing or everything is (AI events per month and AI's share of all events), and whether security is only a MemSec conversation or is showing up across Memphis tech.

## Architecture

```mermaid
flowchart LR
    A[Contentful<br/>Content Delivery API] --> B[extract.py]
    B --> C[(data/raw<br/>untouched JSON snapshot)]
    C --> D[transform.py<br/>flatten, standardize, validate]
    D --> E[(data/clean<br/>clean JSON)]
    E --> F[load.py<br/>dimensions first, then facts]
    F --> G[(PostgreSQL<br/>star schema, hosted on Supabase)]
    G --> H[FastAPI<br/>read-only user]
    H --> I[Next.js dashboard]
    H --> J[MCP server<br/>stdio, GET only]
    J --> K[AI assistant]
    B -. "raw snapshot" .-> L[(Snapshot bucket<br/>optional, private, S3-compatible)]
    D -. "clean snapshot" .-> L
    L -. "replay via load.py" .-> F
```

The dashed arrows are optional. They are used only when the snapshot settings are present (see [Snapshots in object storage](#snapshots-in-object-storage)), and the weekly production run does not use them. The bucket is a local Docker server for now, and the cloud target is GCP.

Each stage writes its output to disk or the database, so any stage can be re-run without repeating the ones before it. The raw snapshot is never edited after it is written.

## Key numbers

From the warehouse after the 2027-01-02 load:

| | |
|---|---|
| Events | 486 (2025-09-05 to 2027-02-27, including upcoming events) |
| Event types | In-Person 392 · Virtual 78 · Hybrid 16 |
| Categories | Networking 198 · Tech Talk 110 · Workshop 53 · AI 46 · Entrepreneur 44 · Conference 23 · Hackathon 12 |
| Groups | 30 in the reference list; 446 of 486 events (91.8%) have a real group |
| Duplicate event IDs | 0 |
| Re-run check | Tested on 2026-11-19 by loading the same file twice: 450 inserted, then 0 inserted and 450 updated; the row count stayed at 450 |

### Data quality fixes

Before writing any cleaning rule, I counted every distinct value per field. The transform then collapses spelling variants with a lookup table, and flags anything unrecognized instead of guessing.

| Field | First audit (435 events): distinct values before → after | Rows corrected, first audit | Rows corrected, latest run (486 events) |
|---|---|---|---|
| Event type | 6 → 3 | 38 | 42 |
| Event category | 9 → 7 | 2 | 1 |
| Start time | 41 → 30 | 17 | 18 |

Examples: "In Person" and "INPERSON" became "In-Person"; "4PM" and "0900" became `16:00` and `09:00`.

## Schema

A star schema with one fact table (one row per event) and four dimensions.

```mermaid
erDiagram
    dim_event_type ||--o{ fact_events : classifies
    dim_event_category ||--o{ fact_events : categorizes
    dim_group ||--o{ fact_events : organizes
    dim_date ||--o{ fact_events : dates
    fact_events {
        text event_id PK
        int date_key FK
        date event_date
        time event_time
        smallint event_type_id FK
        smallint event_category_id FK
        int group_id FK
        text name
        text description
        text short_intro
        timestamptz created_at
        timestamptz updated_at
        boolean is_active
        timestamptz loaded_at
    }
```

Key design decisions (full reasoning in [docs/schema-design.md](docs/schema-design.md)):

- **Event ID as the primary key.** It is Contentful's own ID, so re-running the load cannot create duplicates.
- **Date and time stored separately.** `event_time` is nullable and never filled with a fake value.
- **Catch-all group.** Events without a group point to one placeholder row, so the group key is never null. It is excluded from the "trending groups" results.
- **Soft deletes.** Events missing from a new snapshot are flagged `is_active = false`, never deleted.
- **RSVP excluded.** The source field holds links or "TBD", not counts, so engagement analysis is out of scope.

## Load behavior

`load.py` loads everything in one transaction, in dependency order: groups, event types and categories, dates, then events.

- Events are upserted on `event_id`, so re-running updates existing rows instead of duplicating them. This was checked against the hosted database: the first run inserted 450 events, and a second run of the same file inserted 0 and updated 450.
- Events absent from the new snapshot are flagged inactive. The load refuses to do this if the snapshot contains fewer than half of the currently active events, which guards against a bad extract wiping out the table.
- Rows with missing required fields or an unrecognized type or category are logged and skipped.

## API

Read-only FastAPI service (default port 8000). It connects with a database user that has `SELECT` access only. Interactive docs are available at `/docs` while it runs. Details in [docs/api-design.md](docs/api-design.md).

| Endpoint | Returns |
|---|---|
| `GET /events` | Paginated events (100 per page, newest first). Optional `month` (`YYYY-MM`) and `category` filters. |
| `GET /events/search` | Up to `limit` (1–25, default 10) events, newest first, filtered by text in the name or description (`q`), `group`, `category` and `month`. Built for the [MCP server](#mcp-server). |
| `GET /events/{event_id}` | One event. |
| `GET /stats/events-per-month` | Event counts per month, zero-filled between the first and last month. |
| `GET /stats/ai-events-per-month` | Per month: all events, AI events (AI category or an AI keyword in the name), AI's share, the keyword-only count and whether the month still has upcoming events. Zero-filled. |
| `GET /stats/security-events-per-month` | Per month: MemSec events, and other groups' events with a security keyword in the name. Names the most active other group. |
| `GET /stats/events-per-category` | All-time event counts per category. |
| `GET /stats/events-per-hour` | Event counts by start hour. Events with no time are excluded and counted separately. |
| `GET /trending/groups` | Most active groups in the last `days` (default 90, max 730), with coverage figures. |
| `GET /trending/categories` | Most common categories in the last `days`. |
| `GET /health` | Confirms the API can reach the database. |

## Dashboard

A single-page Next.js app. A Server Component fetches from the API on the server and passes the data to Recharts client components, so the browser never calls the API directly and no CORS configuration is needed. Each chart is titled with the question it answers, shows its own error or empty state, and includes a note about its data limits (group coverage, excluded times). Details in [docs/dashboard-design.md](docs/dashboard-design.md).

## BI charts and weekly summary

I built dashboards and a weekly summary task on the BigQuery marts. Both run on my own computer, not in production.

- **Metabase** (in Docker) shows AI events per month, events per month, and events by category and type, through a read-only BigQuery account.
- **Checked against the dashboard:** on 2026-12-31, total events (486) and AI events for each month matched exactly, from the same snapshot ([results](docs/evidence/reconciliation-2026-12-31.md)).
- **Weekly summary:** a task in the local Airflow DAG, scheduled Mondays at 10:00 AM Memphis time, runs after the reconcile step and writes a summary of the last full week to a private local bucket. It fails, and writes nothing, if the text looks like it holds an email address.

Why Metabase, which SQL is official, costs and limits: [docs/bi-and-reporting.md](docs/bi-and-reporting.md).

## MCP server

A small, read-only [MCP](https://modelcontextprotocol.io) server that lets an AI assistant answer questions about the events data. It runs locally over stdio, started by the AI client on demand, and gets its data by calling the API above with GET requests. It holds no database credentials. Design, setup and demo steps: [docs/mcp-server.md](docs/mcp-server.md).

| Tool | Answers |
|---|---|
| `search_events` | Find or list events by text in the name or description, group, category or month (default 10 rows, maximum 25). |
| `events_per_month` | Events per calendar month, optionally within a month range (most recent 36 months at most). |
| `trending_groups` | Groups ranked by number of events in the last N days (1–730). Counts events only, not RSVPs, attendance or engagement, which the data does not contain. |

How it stays safe:

- **No write path.** The server has no database driver. It sends GET only, to three allowlisted paths on this computer, and the API behind it uses the `SELECT`-only role. Tests fail if write-capable code, a fourth tool, or a non-GET request appears.
- **Validated inputs.** Text is length-limited and restricted to a safe character set, months must be `YYYY-MM`, and numbers must be whole numbers in range. Bad input comes back as a plain tool error.
- **Row-limited results.** A `limit` above 25 is capped at 25 and the result says so. Results report `truncated` when there is more.
- **No secrets.** The server reads no `.env` file and no database variable. A test scans its files and docs for credentials and checks that no `.env` is tracked.

![An AI assistant answering a question about Memphis tech groups using the memphis-events tools](docs/images/mcp-demo.png)

*An AI assistant asked which groups hosted the most events in the last 60 days and how many events there were per month. It called `trending_groups` and `events_per_month`, then reported 76 events in the window with 75 in a group, and the monthly counts.*

## Project structure

Everything lives at the repository root. Run every command below from the root.

```
.
├── extract.py            Contentful → data/raw
├── transform.py          data/raw → data/clean
├── load.py               data/clean → PostgreSQL
├── snapshots.py          optional dated snapshots in an S3-compatible bucket
├── docker-compose.yml    local S3-compatible server for snapshots (development only)
├── requirements.txt
├── requirements-dbt.txt  dbt only (Python 3.13 or older)
├── .env.example
├── sql/
│   ├── create_tables.sql
│   └── create_api_user.sql
├── api/                  FastAPI service
├── dbt/                  dbt marts over the star schema (parallel to the API's SQL; not in the image)
├── mcp_server/           read-only MCP server (calls the API)
├── dashboard/            Next.js dashboard
├── bi/                   local Metabase (BI charts over BigQuery)
├── orchestration/        local Airflow DAG, weekly summary task and reminder (not the production run)
├── databricks/           Databricks (Free Edition) bronze/silver/gold notebooks; not run by CI
├── data/
│   └── reference/groups.json
└── docs/                 design docs, case study, screenshots
```

`data/raw` and `data/clean` are git-ignored.

## Getting started

**Prerequisites:** Python 3.13, Node 22, a PostgreSQL database (a local install works, and so does a hosted one such as Supabase), and a Contentful space with a Content Delivery API token. The extract step needs access to that space, so you cannot reproduce the data without it.

1. **Install Python dependencies.** From the repository root, create a virtual environment named `.venv`:
   ```
   python -m venv .venv
   .venv\Scripts\activate         # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Configure environment variables.** Copy `.env.example` to `.env` in the repository root and fill in the values.

   | Used by | Variables |
   |---|---|
   | `extract.py` | `CONTENTFUL_SPACE_ID`, `CONTENTFUL_ACCESS_TOKEN` (required); `CONTENTFUL_ENVIRONMENT` (default `master`), `CONTENTFUL_CONTENT_TYPE` (optional) |
   | `load.py` | `DATABASE_URL` (or standard libpq `PG*` variables) |
   | API | `API_DB_HOST`, `API_DB_PORT`, `API_DB_NAME`, `API_DB_USER`, `API_DB_PASSWORD` |

3. **Create an empty PostgreSQL database** and point `DATABASE_URL` at it. With Supabase, use the **session pooler** connection string from the project's Connect panel (it works over IPv4, unlike the direct address, which may not). The pooler username includes the project reference, for example `postgres.<project-ref>`.
4. **Run the pipeline**
   ```
   python extract.py          # writes data/raw/events_YYYY-MM-DD.json
   python transform.py        # writes data/clean/events_clean_YYYY-MM-DD.json
   python load.py --init      # first run: creates tables, then loads
   ```
   After the first run, use `python load.py`. Use `--dry-run` to validate without connecting to the database, or `--file PATH` to load a specific file.
5. **Create the read-only API user.** Replace the `CHANGE_ME` password in `sql/create_api_user.sql` and run it as an admin user (pgAdmin for a local database, or the SQL editor on Supabase). Then put the credentials in `.env`. On the Supabase pooler, the username is `api_reader.<project-ref>`.
6. **Start the API**
   ```
   uvicorn api.main:app --reload
   ```
   Open http://localhost:8000/docs.
7. **Start the dashboard**
   ```
   cd dashboard
   cp .env.example .env.local    # sets API_BASE_URL (default http://localhost:8000)
   npm install
   npm run dev
   ```
   Open http://localhost:3000.

## Limitations

- **The API serves whatever was last loaded.** The pipeline runs weekly (Friday night, Central time), so changes in Contentful can take up to a week to appear.
- **Group data depends on the source.** 40 of 486 events (8.2%) have no group and sit in the catch-all, which the trending-groups results exclude.
- **Each event has one category,** so an event that is both a networking event and AI-focused is counted once.
- **No RSVP or engagement data.** The source does not contain counts.
- **A re-created Contentful entry gets a new ID.** The old row is flagged inactive and the new one is inserted as a separate event.
- **The API and dashboard run locally** against the hosted database. They are not deployed.
- **Tests cover the pipeline, the MCP server, the search endpoint, the AI-events endpoint and the security-events endpoint.** A pytest suite covers the cleaning rules, the loader's validation and guards, re-run behavior against a database, the MCP tools (inputs, outputs, limits, read-only guarantees), `GET /events/search`, `GET /stats/ai-events-per-month` and `GET /stats/security-events-per-month` (what counts as an AI or security event, whole-word keyword matching, zero-event months). It runs on every push and pull request. The other API endpoints and the dashboard have no automated tests.
- **The MCP server is local only.** There is no hosting, authentication or remote transport, and it needs the API running.
- **GitHub disables scheduled workflows after 60 days without repository activity,** and the free Supabase project can pause when idle. Either one stops the weekly load until I re-enable it.

## Running the tests

Install the test dependencies, then run everything that needs no database (no secrets or network):

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

The database tests load a tiny fixture file into a throwaway schema and drop it afterwards. They are skipped unless `TEST_DATABASE_URL` is set. Create an empty local database (for example `memphis_test`), then:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres:<password>@localhost:5432/memphis_test"
python -m pytest -m db
```

They never use `DATABASE_URL`, and they refuse to run if the URL's host is not localhost, 127.0.0.1 or ::1, or if it contains "supabase".

## Automation

Two GitHub Actions workflows live in `.github/workflows/`:

- **`tests.yml`** runs on every push and pull request. It runs the full test suite, including the database tests against a throwaway Postgres service container. It has no access to any secrets. A `dbt` job runs the [dbt marts](#dbt-marts) against its own throwaway Postgres (no secrets). A separate `docker` job builds the image, runs the non-database tests inside it with no network, and checks the runtime image (see [Docker](#docker)).
- **`pipeline.yml`** runs the pipeline (tests, then extract, transform, load, then a separate `dbt` job that builds the marts) every Friday night Central time, and can be started by hand from the Actions tab (with an optional dry-run and a `skip_dbt` option). It never runs on pushes or pull requests. Each run writes a summary page with the extract, cleaning, and load counts, and keeps the raw and clean files as an artifact for 30 days. A failed run, including the safeguard that refuses an unusually small snapshot, turns the run red.

The pipeline reads three repository secrets: `CONTENTFUL_SPACE_ID`, `CONTENTFUL_ACCESS_TOKEN`, and `DATABASE_URL` (the Supabase session pooler string). It also reads `CONTENTFUL_CONTENT_TYPE` and `CONTENTFUL_ENVIRONMENT` as repository variables. The `dbt` job reads three more, `DBT_SUPABASE_HOST`, `DBT_SUPABASE_USER` (`dbt_runner.<project-ref>`) and `DBT_SUPABASE_PASSWORD`, all from the session pooler.

Airflow: orchestrated locally with a documented failure drill.

## Docker

The `Dockerfile` builds an image of the pipeline only (`extract.py`, `transform.py`, `load.py`). The API and dashboard are not in it. It is multi-stage:

- **`test`** adds pytest and the tests. CI builds it with `--target test`.
- **`runtime`** is the last stage, so a plain `docker build .` produces it. It runs as a non-root user and contains no tests, pytest, `.env` files or generated data.

Build and run (no secrets are baked into the image; pass them when you run it):

```powershell
docker build --tag pipeline:runtime .
docker run --rm -e CONTENTFUL_SPACE_ID -e CONTENTFUL_ACCESS_TOKEN -e DATABASE_URL pipeline:runtime
```

The default command runs extract, transform and load in order inside one container and stops at the first failure. To run one step, or to try a dry run, replace the command, for example `docker run --rm -e DATABASE_URL pipeline:runtime python load.py --dry-run`. To run the non-database tests in the image: `docker build --target test --tag pipeline:test .` then `docker run --rm --network none pipeline:test`.

On every push, CI builds both images, runs the tests inside the test image, and checks that the runtime image runs as non-root, has no `.env` or data files, ships no test code, and has consistent dependencies. The image is not yet used by the weekly run, which executes the Python scripts directly.

## Snapshots in object storage

A snapshot is a dated, checksummed copy of the pipeline's files in a **private** S3-compatible bucket. It is an addition: the local `data/raw` and `data/clean` files are still written exactly as before, and a run with no snapshot settings behaves exactly as before. Snapshots are the foundation for replaying a load from a past day (a BigQuery load and Airflow backfills are planned).

Snapshots use the S3 API for portability. This project's cloud target is GCP (see B1 and B5). A local S3-compatible server stands in for the bucket during development, and the code works with any S3-compatible endpoint, including Google Cloud Storage's interoperability endpoint.

**Key layout.** One snapshot is one layer on one day. The manifest is written last, so a manifest means the snapshot is complete.

```
raw/2026-12-12/events_2026-12-12.json          untouched extract output
raw/2026-12-12/manifest.json                   names, sizes, SHA-256 checksums
clean/2026-12-12/events_clean_2026-12-12.json  transform output
clean/2026-12-12/manifest.json                 (plus row_count)
```

The `<key>` used by `--snapshot` is the date, for example `2026-12-12`. Reading a snapshot checks every file against its manifest, so a changed or missing file is an error. A snapshot is never silently replaced: a second run on the same day logs a warning and keeps the first one. Set `SNAPSHOT_ALLOW_OVERWRITE=true` to replace it on purpose.

**Settings** (environment variables or `.env`; placeholders are in `.env.example`):

| Variable | Meaning |
|---|---|
| `SNAPSHOT_S3_BUCKET` | Bucket name. Leave it unset and snapshots are off (one log line, nothing else changes). |
| `SNAPSHOT_S3_ENDPOINT_URL` | Any S3-compatible endpoint (a local server now, the GCS interoperability endpoint later). Required for a local server. Leave unset only for a native S3 bucket. |
| `SNAPSHOT_S3_ACCESS_KEY_ID`, `SNAPSHOT_S3_SECRET_ACCESS_KEY` | Credentials. |
| `SNAPSHOT_S3_REGION` | Defaults to `us-east-1`. |
| `SNAPSHOT_ALLOW_OVERWRITE` | Defaults to false. |

A snapshot that cannot be written (bad credentials, server down, snapshot already exists) logs one warning and the run carries on. It never fails a normal run.

**Run it locally.** The local server is optional: you start it yourself, only when you want snapshots, and no GitHub Action uses it. Choose any local-only key pair (not a real credential), set it for this PowerShell session, and start the server:

```powershell
$env:SNAPSHOT_S3_BUCKET = "mtsn-snapshots"
$env:SNAPSHOT_S3_ENDPOINT_URL = "http://127.0.0.1:9000"
$env:SNAPSHOT_S3_ACCESS_KEY_ID = "<local-access-key>"
$env:SNAPSHOT_S3_SECRET_ACCESS_KEY = "<local-secret-key>"
docker compose up -d
```

The `$env:` values last only for that PowerShell window, so set them again in a new window, or put the same lines in `.env`, which both `docker compose` and the pipeline read. Then run `python extract.py` and `python transform.py` as usual; each logs where it wrote its snapshot. The bucket stays empty until one of those steps runs with the settings in place. The console is at http://127.0.0.1:9001. `docker compose down` stops the server and keeps the data; `docker compose down -v` deletes it.

**Load from a snapshot.**

```powershell
python load.py --snapshot 2026-12-12
```

This takes the clean rows from `clean/2026-12-12/` instead of the local files. Everything after that is the same code as a normal load, so the half-size guard, soft deletes and the catch-all group all apply, and a second identical load inserts 0 rows. A missing key lists the keys that exist, and missing settings name the variables to set. The groups reference file is not part of the snapshot: a replay uses the current `data/reference/groups.json`.

**Why the bucket is private.** The raw data contains contact emails taken from event descriptions. The bucket has no public or anonymous policy, the local server's ports are published on `127.0.0.1` only, and credentials come only from the environment (`.env` is git-ignored and excluded from the Docker image). A test checks the compose file for both, and an optional integration test (`SNAPSHOT_IT=1`, skipped by default and never run in CI) proves that anonymous list, read and write requests are refused. Logs and manifests contain names, sizes and checksums, never event content or credentials.

The local server is [RustFS](https://github.com/rustfs/rustfs), because the official MinIO images are no longer published. Nothing in the code depends on it.

## Databricks lakehouse layer (Free Edition)

**Status: run once in Databricks Free Edition (2026-11-29).** The silver MERGE ran three times and the event, type, category, group and dimension counts matched Postgres for the pinned 2026-11-28 snapshot; results and caveats are in the [case study](docs/case-study.md). The four dashboard queries ran without errors but were not compared against Postgres, and the removed-event (`is_active = false`) path was not exercised.

The `databricks/` folder loads a weekly clean snapshot into bronze, silver and gold Delta tables on Databricks Free Edition (PySpark notebooks, `MERGE INTO` keyed on `event_id`, gold SQL for the dashboard questions). The Postgres pipeline stays the source of truth and is unchanged. There is no live connection from Databricks to Supabase or Contentful, no paid compute, and no scheduling inside Databricks; the snapshot is uploaded by hand. Nothing in `databricks/` is run by CI or included in the Docker image. Setup and run steps: [databricks/README.md](databricks/README.md).

Free Edition limits that shape the design (checked against the official docs on 2026-11-28):

- Serverless compute only, with a fair-use quota and no published daily number; compute can be shut down for the rest of the day when it is exceeded ([limitations](https://docs.databricks.com/aws/en/getting-started/free-edition-limitations)).
- Outbound internet is limited to trusted domains, one SQL warehouse (2X-Small), at most 5 concurrent job tasks, and no R or Scala (same page).
- Non-commercial use only, no SLA, and inactive accounts may be deleted (same page).
- On serverless, RDD APIs are not supported and DBFS access is limited, so files go through Unity Catalog volumes ([serverless limitations](https://docs.databricks.com/aws/en/compute/serverless/limitations), [volumes](https://docs.databricks.com/aws/en/ingestion/file-upload/upload-to-volume)).
- Not stated in the docs, so not assumed: CLI, REST API and personal-access-token availability, and the default catalog and schema names.

## dbt marts

The `dbt/` project builds four tested marts on top of the star schema that mirror the API, plus `mart_event_listing` (one row per event, for the [weekly summary](#bi-charts-and-weekly-summary); not built on Supabase). It is a **parallel layer**: the API does not read it, and nothing in `api/` changed.

![dbt lineage graph: the five star-schema sources feed stg_events, which feeds four marts; two singular tests are shown as nodes](docs/images/dbt-lineage.jpg)

| Mart | Mirrors | Notes |
|---|---|---|
| `mart_events_per_month` | `GET /stats/events-per-month` | Zero-filled between the first and last month. |
| `mart_category_type_distribution` | `GET /stats/events-per-category` | Adds the event-type split, which the API does not expose. Summed over type it equals the API figure. |
| `mart_trending_groups` | `GET /trending/groups` | A **view**, so the 90-day window (`trending_window_days`) is evaluated when it is read, like the API. Catch-all group excluded. |
| `mart_ai_events_per_month` | `GET /stats/ai-events-per-month` | AI = category `AI` or a whole-word keyword in the name. `has_upcoming_events` is fixed at build time (it is a table). |

They are built into their own `analytics` schema, never the star schema's schema, so `load.py` and the read-only API role are unaffected.

### What `load.py` owns and what dbt owns

| `load.py` (and `transform.py`) | dbt |
|---|---|
| Extract-to-warehouse: creating the star schema, filling the dimensions and `fact_events` | Everything downstream of the star schema: staging view, marts |
| Validation, deduplication (upsert on `event_id`), soft deletes | Tests on what is in the warehouse: `unique`, `not_null`, `relationships`, `accepted_values` (3 event types, 7 categories) |
| The **rejected-row gate**: invalid rows are skipped and counted in the load log, and `scripts/run_summary.py gate` fails the run | `assert_no_row_load_py_would_reject`: a singular test that fails if a row the loader would have rejected is sitting in `fact_events` |

Rejected rows never reach Postgres, so dbt cannot count them. That test only proves nothing the loader would reject got in by another route. dbt only reads the star schema; it never writes to it.

### Which SQL is canonical

**The API's queries (`api/db.py`) are canonical for the dashboard.** The marts are a verified parallel implementation. A mismatch between a mart and the API is a bug in one of them.

Two things enforce this. `tests/test_dbt_parity.py` checks that dbt's AI keyword list, AI category and 90-day window equal the API's, and, after `dbt build`, that each mart returns the same figures as the matching API function. CI runs it and fails if it is skipped. Do not repoint the API at the marts without a ticket that changes this rule.

### Run it

dbt needs Python 3.13 or older (dbt-core does not import on 3.15) and a Postgres. Use a throwaway one, not the hosted database:

```powershell
pip install -r requirements-dev.txt -r requirements-dbt.txt
$env:DATABASE_URL = "postgresql://postgres:<password>@localhost:5432/memphis_test"
python load.py --init --file tests/fixtures/events_clean_small.json   # or load real data
$env:DBT_CI_PASSWORD = "<password>"
cd dbt
dbt build --target ci
dbt docs generate --target ci; dbt docs serve --target ci
```

`dbt/profiles.yml` has two targets, `ci` (the default) and `supabase`. Every value comes from an environment variable (`DBT_CI_*`, `DBT_SUPABASE_*`); the source schema defaults to `public` (`DBT_SOURCE_SCHEMA`). CI seeds its throwaway Postgres by running `load.py --init` on the 5-event test fixture, then runs `dbt build`, the parity tests and `dbt docs generate` (the docs are uploaded as the `dbt-docs` artifact).

dbt runs weekly in production. After a fully green load, the `dbt` job in `pipeline.yml` runs `dbt build --target supabase`, which builds and tests the marts in the `analytics` schema on Supabase. It connects as the `dbt_runner` role (`sql/create_dbt_user.sql`), which can read the five star-schema tables and write only to `analytics`. A dbt failure, including a failed test, turns only the `dbt` job red; the load job has already finished. The run summary shows the models built and the tests passed or failed. A manual run can skip it with the `skip_dbt` input, and a dry run never runs it. `mart_ai_events_per_month` is a view, so `has_upcoming_events` is evaluated when it is queried. The API and dashboard still read `api/db.py`, not the marts.

The parity tests stay in CI: `TEST_DATABASE_URL` refuses Supabase by design. A migration that drops or retypes a star-schema table in `public` must start with `DROP SCHEMA analytics CASCADE`, because the marts' views depend on those tables; the next weekly dbt run rebuilds them.

## Documentation

- [Databricks layer](databricks/README.md)
- [Schema design](docs/schema-design.md)
- [API design](docs/api-design.md)
- [MCP server](docs/mcp-server.md)
- [Dashboard design](docs/dashboard-design.md)
- [Case study](docs/case-study.md)
- [Warehouse comparison](docs/warehouse-comparison.md)

## About

Built by [JC Smiley Jr.](https://github.com/jcsmileyjr), founder of [Tech Scene Media](https://memphistechscene.com), on the event data behind the Memphis Tech Scene newsletter.
