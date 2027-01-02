# Building a Production-Style Data Pipeline for 469 Memphis Tech Events

**Python ETL → PostgreSQL + BigQuery warehouses → dbt → FastAPI → Next.js dashboard → GitHub Actions → Docker**

**Also built locally, to learn: Kafka (Redpanda) → Airflow → Metabase**

I built an automated data pipeline that turns 469 Memphis Tech Scene event listings from a publishing CMS into a clean, queryable PostgreSQL warehouse, then serves that data through an API, a dashboard and a read-only MCP server for AI assistants.

The pipeline runs weekly, validates the data before loading it, prevents duplicate records on re-runs, and fails the workflow when rows are rejected.

I then added dbt models on top of the warehouse and a second warehouse on Google BigQuery. On BigQuery I tested idempotent loads, recovery from a bad load, per-job cost caps and least-privilege access, and five dbt objects matched the Postgres copy row for row (section 13).

On my own computer I also orchestrated a second copy of the pipeline with Airflow (section 14), then added Metabase charts and a weekly summary task (section 15). Neither replaces the production run.

**Links:** [Code on GitHub](https://github.com/jcsmileyjr/memphis-tech-events-pipeline) · [Test and pipeline runs](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/actions)

![The Memphis Tech Events dashboard: a total card and five charts, ending with AI events per month and AI's share of all events](images/dashboard.png)

---

## What this demonstrates

- **Data engineering:** Python ETL from the Contentful API into PostgreSQL
- **Data modeling:** a star schema designed around the questions the data needed to answer
- **Data quality:** audited the source data before writing cleaning rules
- **Reliability:** re-runnable loads, validation guards, a rejected-row gate, and run summaries
- **Automation:** pytest and GitHub Actions on every push and pull request, plus a scheduled weekly pipeline
- **Delivery:** a read-only FastAPI service, a Next.js dashboard and a read-only MCP server
- **Infrastructure:** a Docker image built and checked in CI
- **Cloud warehouses:** a second warehouse on BigQuery with an idempotent load, tested recovery from a bad load, per-job cost caps and least-privilege service accounts (section 13)
- **Orchestration:** a local Airflow DAG with safe retries, alerts, a backfill into a separate copy and a failure drill (section 14)
- **BI and reporting:** Metabase charts through a read-only account, and a weekly summary task with an email-address check (section 15)

## Results at a glance

| Result | Outcome |
|---|---|
| Events loaded | **469** across 16 months |
| Duplicate protection | A second identical load inserted **0** new rows |
| Data quality | About **9%** of event-type values needed standardizing |
| Time cleanup | **18** inconsistent start times standardized in the latest run |
| Automation | Weekly scheduled pipeline with a run summary |
| Failure protection | The workflow fails when any row is rejected |
| API | Read-only FastAPI service |
| Dashboard | Next.js dashboard answering six analytical questions, including whether AI is growing or everything is |
| MCP server | Read-only, three tools, GET requests only, no database credentials |
| Second warehouse | BigQuery loaded by hand, with five dbt objects reconciled row for row against a local Postgres |
| Local orchestration | Airflow DAG, with three failures caused on purpose and recovered from |
| BI check | On 2026-12-31, total events (486) and AI events for each month matched the dashboard's API exactly |

---

## Project takeaway

This project started as a simple question:

> **Can the Memphis Tech Scene's event history become useful data instead of remaining publishing content?**

The result is a repeatable pipeline that takes messy CMS data through extraction, transformation, validation, warehousing, API delivery, and visualization.

More importantly, the project shows the engineering decisions that make a pipeline trustworthy:

**measure the source → design around real questions → preserve raw data → validate aggressively → make loads re-runnable → separate secrets from untrusted code → expose only what consumers need.**

---

# 1. The problem

The Memphis Tech Scene newsletter publishes community technology events every week. The events live in Contentful, a CMS designed for publishing rather than analysis.

That created three practical problems:

1. **The data was difficult to query.** Contentful could store the events, but it had no query layer for questions such as "How many events happen each month?"
2. **The data wasn't consistently structured.** Several fields were free text, so the same value was typed in different ways.
3. **The API response wasn't analysis-ready.** Events arrived as nested JSON with linked entries, not rows and relationships.

### Goal

Turn the publishing data into a **trustworthy, queryable data system** that could:

- preserve the original source data
- clean and validate inconsistent values
- support analytical queries
- refresh automatically
- expose the data through an API
- show the results in a simple dashboard

---

# 2. The solution

I built a small end-to-end data platform:

```mermaid
flowchart LR
    A[Contentful<br/>Content Delivery API] --> B[extract.py<br/>paginated pull]
    B --> C[(data/raw<br/>untouched JSON snapshot)]
    C --> D[transform.py<br/>flatten, standardize, validate]
    D --> E[(data/clean<br/>clean JSON)]
    E --> F[load.py<br/>dimensions first, then facts]
    F --> G[(PostgreSQL<br/>star schema, hosted on Supabase)]
    G --> H[FastAPI<br/>read-only DB user]
    H --> I[Next.js dashboard]
    H --> J[MCP server<br/>read-only, stdio]
    G --> K[dbt<br/>5 models, 37 tests]
    K --> L[(analytics marts<br/>on Supabase)]
    E -. "manual" .-> M[bq_load.py]
    M -.-> N[(BigQuery<br/>star schema)]
    N -.-> O[dbt on BigQuery<br/>same models]
```

Each stage has one responsibility and can be re-run without repeating the ones before it.

Two GitHub Actions workflows surround the pipeline:

```mermaid
flowchart LR
    subgraph T[tests.yml: every push and pull request, no secrets]
        P1[pytest, no database] --> P2[database tests<br/>throwaway Postgres] --> P3[Docker build and checks]
    end
    subgraph W[pipeline.yml: Friday schedule or manual run, uses secrets]
        W1[tests] --> W2[extract → transform → load] --> W3[rejected-row gate<br/>and run summary]
    end
```

The separation is intentional: the test workflow never receives real credentials, and the workflow that reads them never runs for pull requests.

---

# 3. Architecture

**Data:** Python, requests, pandas, PostgreSQL, SQL
**Warehouse:** Supabase-hosted PostgreSQL
**API:** FastAPI, Pydantic
**Frontend:** Next.js 16, React 19, TypeScript, Tailwind CSS, Recharts
**AI access:** Python MCP SDK (FastMCP), read-only
**Testing:** pytest
**Automation:** GitHub Actions
**Containerization:** Docker
**Snapshot storage (optional):** S3-compatible bucket (RustFS in Docker locally; GCP is the cloud target)
**Transformation:** dbt (five models and 37 data tests in production; a sixth model for the weekly summary)
**Second warehouse:** BigQuery, loaded by hand
**Local learning path:** Redpanda, Airflow, Metabase

```mermaid
flowchart LR
    A[Contentful] --> B[extract.py] --> C[(data/raw)] --> D[transform.py] --> E[(data/clean)] --> F[load.py] --> G[(Supabase Postgres)]
    B -. "raw snapshot" .-> L[(Snapshot bucket<br/>optional, private)]
    D -. "clean snapshot" .-> L
    L -. "replay via load.py" .-> F
```

The dashed arrows are the optional snapshot side copy. The weekly production run does not use them.

**dbt marts.** Five dbt models (one staging view and four marts, two of them tables and two views) build on the star schema in a separate `analytics` schema, with 37 data tests. They run in CI against a throwaway Postgres and weekly in production against Supabase after a green load. The same models also run on BigQuery through portable macros, so one set of SQL serves both warehouses (section 13). A sixth model, `mart_event_listing` (one row per event, public fields only), feeds the weekly summary. It runs in CI and on BigQuery, bringing the tests there to 42, and is deliberately not built on Supabase.

The warehouse is a star schema with one fact table and four dimensions. The fact table is keyed by Contentful's source event ID.

```mermaid
erDiagram
    dim_event_type ||--o{ fact_events : classifies
    dim_event_category ||--o{ fact_events : categorizes
    dim_group |o--o{ fact_events : organizes
    dim_date ||--o{ fact_events : schedules

    fact_events {
        text event_id PK
        integer date_key FK
        date event_date
        time event_time
        smallint event_type_id FK
        smallint event_category_id FK
        integer group_id FK
        text name
        boolean is_active
    }
```

The schema was designed around four questions:

- How many events happen per month?
- Which categories dominate?
- Which groups are most active?
- What time of day do events usually start?

That kept the warehouse focused on real analytical needs instead of modeling every field just because the source had it. A fifth question, "Is AI growing, or is everything?", was added later with **no schema or pipeline change**: the category and the event name were already in the star schema, so it needed one new read-only query. A sixth, "Is security only a MemSec conversation, or is it showing up across Memphis tech?", was added the same way. Dates are stored as a `DATE` plus a nullable `TIME`, matching the source (a date and a Memphis wall-clock time). A missing time stays NULL and no time zone conversion can shift an evening event to the next day.

---

# 4. Data quality: audit first, then transform

One of the most important decisions was to **profile the real data before writing cleaning rules**.

The audit showed that several assumptions about the source were wrong. For example:

- Event types appeared in several formats: `In Person`, `INPERSON`, `VIRTUAL`.
- Start times appeared as `18:00`, `9:15`, `0900`, `1730`, `4PM`, and `11AM`.
- The group field was more complete than I expected. Every event had a group ID, but 40 of the latest 469 used the source's "Random Group" catch-all, so 429 (91.5%) have a real group.
- RSVP data was a registration link, not an attendance count, so it could not support engagement analysis.
- Only 4 events were labeled AI even though more were AI-focused. I relabeled them at the source, and the AI category now holds 43. It is still applied inconsistently: 39 of those 43 belong to one group, and none were filed as AI from November 2025 to February 2026 even though AI-titled events exist in those months. The same radio show was category AI one week and Networking the next. That is why the AI chart (section 7) also matches keywords in event names instead of trusting the category alone.

Instead of hiding those problems inside transformation code, I used the audit to decide what the pipeline should do.

### Example: event type normalization

The pipeline standardizes known variations through a lookup table, not one-off fixes. Unknown values are flagged, not guessed. My manual count of 38 rows that needed fixing became the check: the script found the same 38.

### Example: time normalization

The pipeline converts mixed time formats into `HH:MM`. One `23:59` value looked like a placeholder, not a real start time. I corrected it in Contentful instead of teaching the pipeline to hide the bad source value. That keeps the pipeline defensive while also improving the source system.

### What the warehouse shows

Event types are mostly In-Person (379), then Virtual (74) and Hybrid (16). Networking leads categories with 191 events, then Tech Talk (109) and Workshop (49). Events peak at 45 in April 2026, and the most active group is Midsouth Makers with 58. By category or name, 107 of the 469 events are about AI. AI was 7-20% of each month's events from September 2025 to February 2026 and 23-40% from March 2026 on (May, at 5.7%, is the exception). Months hold only a few dozen events, so that is a description, not a trend line.

---

# 5. Reliability and data integrity

The pipeline is designed to be safe to run repeatedly.

### Idempotent loading

The loader uses the source event ID as the key and performs an upsert. I verified the behavior against the hosted database:

| Run | Result |
|---|---|
| First load | 450 inserted, 0 updated |
| Second load of the same data | 0 inserted, 450 updated |

The warehouse stayed at 450 events (its size at the time). That test matters because "re-runnable" is only a design claim until the second run proves it.

### Protecting against bad extracts

Removed events are flagged as inactive instead of deleted. The loader also refuses a snapshot that is less than half the current warehouse size, which protects the warehouse from mass deactivation if an extract unexpectedly returns a tiny dataset.

That guard counts rows, not content. A load with wrong names passes it. That is why I tested recovery separately, from a snapshot and from time travel, on the BigQuery copy (section 13).

### Rejected-row gate

The loader can skip invalid rows and still exit successfully, so a technically successful workflow could produce an incomplete warehouse. I added a gate that turns the run red if any rows are rejected. The run summary reports the extract, transform and load counts so the result is visible instead of buried in logs.

---

# 6. Automation and CI/CD

### Test workflow

Runs on every push and pull request. It:

- runs the test suite
- runs database tests against a throwaway PostgreSQL container
- fails if database tests are unexpectedly skipped, since a skipped test looks green but proves nothing
- builds and checks the Docker image
- uses no repository secrets

### Pipeline workflow

Runs every Friday night (Central time) and can also be started manually, with an optional dry run. It:

1. runs the non-database tests
2. extracts the current Contentful data
3. transforms and validates it
4. loads PostgreSQL
5. fails if any row was rejected
6. writes a run summary
7. stores the raw and clean files as artifacts for 30 days

After a fully green load, a separate `dbt` job builds and tests the dbt marts in an `analytics` schema on Supabase. It connects as a role that can read the star schema and write only to `analytics`, so dbt cannot change the loaded data. A dbt failure turns only that job red and is listed in the run summary; the load has already finished. The AI-events mart is a view, so its "has upcoming events" flag is computed when it is queried and cannot go stale between runs. The API and dashboard still read the API's own SQL.

The BigQuery load and its snapshots are not part of this workflow. They are manual for now.

**Pull-request code should never have access to real credentials.** That was one of the most important design decisions in the project. The pipeline workflow also masks pieces of the database connection string so a connection error can't leak them into a public log, and a concurrency rule stops two loads from running at once.

### Docker

The pipeline has a multi-stage Dockerfile. The runtime image runs as a non-root user and contains no tests, `.env` files or generated data. CI verifies each of those on every push. The image is built and checked in CI but is not yet used by the weekly run, which executes the Python scripts directly.

---

# 7. API and dashboard

A read-only FastAPI service sits on top of the warehouse. Its database user has `SELECT` access only, so a bug or malformed request cannot modify the warehouse.

The main endpoints provide paginated events, a single event, events per month, AI events per month, events per category, events by start hour, recent activity by group and by category, and health status. "Trending" means event counts over a recent window (90 days by default), because the source has no RSVP numbers and popularity can't be measured.

The dashboard is a Next.js application that answers six questions: the four the warehouse was designed around, plus whether AI is growing or everything is, and whether security is showing up beyond MemSec. It fetches from the API in Server Components, so the browser never calls the API directly. Each chart handles its own error and empty states and notes the limits of its data.

### AI events over time

The fifth chart shows AI events per month as bars and AI's share of all events as a line. The share matters because it separates "AI is growing" from "everything is growing".

An event counts as AI if its category is AI, or its name contains a keyword as a whole word (AI, LLM, GPT, machine learning, artificial intelligence, agent, agentic, and product names such as Copilot, Gemini and Claude). The match runs at query time, so nothing is stored in the warehouse and the rule can change without reloading data. By this rule 107 of the 469 events are AI events, and 64 of those matched by keyword only.

The page shows its own uncertainty. The note states the definition and the keyword-only count. The latest month still has upcoming events, so it is a hatched bar with a hollow marker. The share is not smoothed, because smoothing would reshape the API's data and the counts are small.

![AI events per month as blue bars and AI's share of all events as an orange line; the latest month is a hatched bar with a hollow marker because it still has upcoming events](images/ai-share-chart.png)

### Security beyond MemSec

The sixth chart stacks MemSec's events against everyone else's, by month. Every MemSec event counts. Another group's event counts if its name contains a security keyword as a whole word; hackathons do not. The page names the most active other group, because one recurring series can make security look more widespread than it is.

### MCP server

A small read-only [MCP](https://modelcontextprotocol.io) server lets an AI assistant ask questions about the events (search events, events per month, trending groups). It runs locally over stdio and calls the existing API with GET requests, so it holds no database driver and no credentials. Inputs are validated and length-limited, results are row-capped, and tests fail if write-capable code or a fourth tool appears. It does not expose the AI-over-time endpoint. Details: [mcp-server.md](mcp-server.md).

---

# 8. Engineering decisions that mattered

The most important decisions were not the choice of frameworks. They were decisions about **what the data meant and how the system should behave when something went wrong.**

### Keep the raw snapshot
Raw API data is preserved before transformation, so cleaning rules can be changed and re-run without hitting the source API again.

### Keep dated snapshots in a private bucket
When snapshot settings are present, a run saves a dated raw and clean snapshot to a private S3-compatible bucket, with a manifest of file sizes and checksums, in addition to the local files. A snapshot is never silently overwritten, and failing to write one never fails the run. `load.py --snapshot <date>` replays a past load through the same load path, so the existing guards still apply, and a second identical load inserts 0 rows. Locally the bucket is RustFS in Docker. The cloud target is GCP, and the same code is intended to work with Google Cloud Storage later, but that hasn't been tested. The weekly production run is unchanged: plain Python from Contentful to Supabase, with snapshots only as a side copy. The bucket is private because the raw data contains contact emails.

### Use the source event ID
The source ID is a stable key for upserts and duplicate protection.

### Don't invent missing data
I removed RSVP-based questions because the source held registration links, not attendance counts.

### Model the catch-all honestly
"Random Group" is the source's catch-all for events without a real group. I kept it as a real source value and added an `is_catch_all` flag so group rankings can exclude it without hard-coding an ID.

### Keep the API narrow
The API is built around the dashboard's actual needs, not every warehouse field.

### Define "AI event" at query time
The rule lives in one place in the API (a pattern plus the category), not in the pipeline or a stored column, so changing it needs no reload and no schema change.

### Match whole words in names only
A naive substring match added 54 wrong events (for example "email" and "training" contain "ai"). Searching event descriptions added 41 more hits, and about half looked wrong: a mock-interview event mentions "AI engineers" in passing. Whole words in names stay readable and explainable.

### Add product terms instead of an exclusion list
Names such as "GitHub Copilot in 2026" or "Working with Claude Cowork" never say "AI". Adding the product terms found 10 correct events. An exclusion list for false positives would need constant upkeep and hide judgment calls, so I did not build one. A wrong category is better fixed in the source.

### Show the uncertainty
The AI chart prints its definition, how many events matched by keyword only, and marks the provisional month, instead of presenting one clean number.

### Give AI assistants read-only access through the API
The MCP server calls the API, not the database, so it inherits the `SELECT`-only account and needs no database credentials of its own.

### Use a read-only database account
The API only needs `SELECT`, so it has no permission to modify data.

### Separate trusted and untrusted execution
Tests run on pull requests without secrets. The pipeline that reads secrets runs only on a schedule or by hand.

### No key files for the second warehouse
Each BigQuery job has its own service account with the smallest roles that work, reached by impersonation, so no key file exists to leak. A test fails if a key file is committed.

### Caps per job, plus an alert
A cost cap refuses a too-large query before it runs. A budget alert only emails me. I use both, because neither does the other's job.

### Authorize the dataset, not each view
One entry lets every view in the `analytics` dataset read the raw tables for a reader who cannot read those tables directly.

---

# 9. How I worked with AI

I used AI coding tools as implementation assistance, not as the decision-maker. I defined the analytical questions and schema decisions, used Claude Code to profile the data and help draft the code, then reviewed the output against my own audit.

Several decisions were mine and changed the implementation:

- I rejected RSVP as a meaningful metric.
- I identified "Random Group" as a catch-all, not a real organization.
- I corrected the `23:59` source value instead of adding a transformation rule.
- I chose to keep `dim_date` and to preserve removed events with `is_active`.
- I defined what "trending" means for this dataset.
- I limited the API to what the dashboard needs.
- I chose Next.js after trying Power BI and not getting on with its workflow.
- For BI charts over the warehouse I chose Metabase over Lightdash: it needed no changes to existing dbt models and less to run.
- I ran the load twice against the hosted database to verify the re-run behavior myself.
- For the AI chart, I had the work done in gated phases: read-only queries first, a written proposal I approved, then implementation.
- I chose to add product terms to the keyword list instead of searching descriptions or maintaining an exclusion list, after seeing which events each option added.
- I ran the new database tests against a local PostgreSQL myself.
- For the BigQuery work, I used three phases per step: diagnose (read only), propose (describe the exact change), then implement and verify, with my approval between phases. I ran every cloud command myself, and the assistant never created or changed anything in Google Cloud.

The important part was not generating code quickly. It was **reviewing the output against the data and overriding the implementation when the evidence required it.**

---

# 10. What I learned

### Profile the data before designing the pipeline
Several assumptions in my original project brief were wrong. Measuring the real data early kept them from becoming architecture.

### Test behavior, not just code paths
Loading the same data twice and checking that no duplicates appear proves more than checking that an upsert function exists.

### Check how a label is used before charting it
The AI category alone would have shown zero AI events for four months, which measures how events were labeled, not what happened. Querying the data first showed that, and led to matching names too.

### A successful process can still produce a bad result
The rejected-row gate exists because a job that exits cleanly can still leave incomplete output.

### Guards, backups and recovery are three layers
A guard that counts rows missed bad content. I only learned that by loading bad data on purpose, then restoring the original.

### A cost cap is not a budget
A cap protects one job. An alert warns about the month. Neither does the other's job.

### What I'd do differently
Write the tests and schedule the pipeline from the start, not after the first manual loads. Doing so would have caught problems sooner and kept the warehouse current from the first week.

---

# 11. Limitations and next steps

This project is intentionally not presented as a finished production platform.

- The warehouse refreshes weekly, not continuously. GitHub disables scheduled workflows after 60 days without repository activity, and the free Supabase project can pause when idle. Either one stops the weekly load until I re-enable it.
- RSVP or attendance data isn't available, so "trending" shows where organizers put their events, not what attendees choose.
- About 9% of events have no real group, so group rankings should show their coverage.
- Historical data begins in September 2025.
- Only a start time is stored, with no end time, venue or address.
- Removed-event handling is implemented but hasn't been exercised against a real removal.
- Tests cover the pipeline, the MCP server, the search endpoint, the AI-events endpoint and the security-events endpoint. The other API endpoints and the dashboard have no automated tests.
- "AI event" is a name-keyword heuristic on top of an inconsistent category. It can miss AI events whose names use a term not on the list, and can match one that is not about AI. The latest month is provisional, and the first month starts partway through.
- The Docker image is not used by the weekly run.
- The production run has no alerting beyond a failed GitHub Actions run. Discord alerts exist only for the local Airflow DAG.
- Airflow and Metabase run on one laptop, not at the same time. A scheduled run happens only if the laptop is on and Airflow is started.
- BigQuery is loaded by hand and is not part of the weekly run.
- The BigQuery marts were reconciled against a local Postgres, not Supabase's live marts.

### Next

1. Add tests for the remaining API endpoints and the dashboard.
2. Publish a weekly summary, and confirm that scheduled runs succeed two weeks in a row.
3. Run the weekly pipeline from the Docker image, or remove the unused image.
4. Add stronger operational alerting.
5. Consider Contentful's Sync API for incremental loads and explicit deletions.
6. Decide whether the Next.js dashboard should read BigQuery. Metabase already does, through a read-only account; the dashboard does not.
7. Automate the BigQuery load and snapshots, which needs keyless authentication from GitHub Actions.

---

# 12. Lakehouse layer on Databricks Free Edition: reconciliation note

> **Status: run in Databricks Free Edition on 2026-11-29 (UTC).** The Delta numbers below are copied from the notebooks' own output, the Postgres numbers from `reconcile/postgres_counts.sql` run in the Supabase SQL editor, and the "File" column is computed from the pinned snapshot file. The four dashboard queries (monthly, category, top groups, hourly) ran without errors and their results looked right to the author, but they were not compared against Postgres or the dashboard. The removed-event path (`is_active = false`) was not exercised because no run removed an event.

The Postgres pipeline stays the source of truth. The `databricks/` folder loads the same clean snapshot into bronze, silver and gold Delta tables (PySpark, `MERGE INTO` on `event_id`, SQL for the four dashboard questions) to show lakehouse skills on data already trusted. Design and run steps: [databricks/README.md](../databricks/README.md).

### Snapshot and load times

| | |
|---|---|
| Pinned snapshot | `events_clean_2026-11-28.json` (Friday 2026-11-27 scheduled run) |
| sha256 | `ea9a221cef9ea6da1ac7fd5362a672f12012964bad80166de07746d71a030f81` |
| Postgres load time (`postgres_max_loaded_at_utc`) | 2026-11-28T12:03:53Z. The oldest active row has the same `loaded_at`, so all 469 rows come from one load. This is later than the 03:23 UTC cron time, which is plausible for a delayed scheduled run. |
| Delta silver runs (`silver_run_log`) | 2026-11-29T00:26:01Z (run 1), 00:32:30Z (run 2), 00:41:20Z (run 3, pinned file) |
| Timing | Postgres's last load (2026-11-28T12:03:53Z) predates all three Delta runs, and the next scheduled load is Friday 2026-12-04, so the pinned snapshot was the current Postgres state when the comparison was made. |

### Re-run check (three loads)

Expected numbers come from `snapshot_stats.py runs`, which compares `event_id`s between the files. Actual numbers are copied from the notebook's printout and `silver_run_log`.

| Run | File | Expected inserted / updated | Actual inserted / updated (MERGE metrics) | Rows / active after |
|---|---|---|---|---|
| 1 | `events_clean_2026-11-07.json` | 440 / 0 | 440 / 0 | 440 / 440 |
| 2 | `events_clean_2026-11-07.json` again | 0 / 440 | 0 / 440 | 440 / 440 |
| 3 | `events_clean_2026-11-28.json` (pinned) | 29 / 440 (48 of the 440 differ in content) | 29 / 440 | 469 / 469 |

In each run the MERGE's own metrics (`numTargetRowsInserted`, `numTargetRowsUpdated`) equal both the expected numbers from the file comparison and the notebook's independent ID-diff, and 0 rows were deactivated or deleted.

Postgres, for comparison, reported 0 inserted and N updated on a re-run of the same file, because `load.py` updates every matched row. Silver does the same on purpose, and run 2 matches that behavior: 0 inserted, 440 updated. One caveat on what this proves: silver refreshes `loaded_at` on every matched row, so those 440 rows did change, and the run does not show whether Databricks would count a matched row whose values were all identical. The Databricks metrics also include `numTargetRowsMatchedUpdated` and `numTargetRowsNotMatchedBySourceUpdated`, which the documentation does not list; they read 440 and 0 in run 3.

### Count comparison (active events)

| Metric | Key | File | Delta (silver and gold) | Postgres | Match? |
|---|---|---|---|---|---|
| Events, total | | 469 | 469 | 469 | Yes |
| Events, inactive | | 0 | 0 | 0 | Yes |
| Per type | In-Person | 379 | 379 | 379 | Yes |
| Per type | Virtual | 74 | 74 | 74 | Yes |
| Per type | Hybrid | 16 | 16 | 16 | Yes |
| Per category | Networking | 191 | 191 | 191 | Yes |
| Per category | Tech Talk | 109 | 109 | 109 | Yes |
| Per category | Workshop | 49 | 49 | 49 | Yes |
| Per category | Entrepreneur | 44 | 44 | 44 | Yes |
| Per category | AI | 43 | 43 | 43 | Yes |
| Per category | Conference | 23 | 23 | 23 | Yes |
| Per category | Hackathon | 10 | 10 | 10 | Yes |
| Real group / catch-all | | 429 / 40 | 429 / 40 | 429 / 40 | Yes |
| Rows: type, category, group, date dimensions | | 3, 7, 30, 3,774 | 3, 7, 30, 3,774 | 3, 7, 30, 3,774 | Yes |
| Event date range | | 2025-09-05 to 2026-12-29 | 2025-09-05 to 2026-12-29 | 2025-09-05 to 2026-12-29 | Yes |

### What matched, what differed, and why

- **Matched:** every row of the count comparison above: event total, inactive count, per type, per category, real group vs catch-all, dimension row counts, and the event date range. The three silver runs also matched their expected insert and update counts.
- **Differed:** nothing in the compared counts.
- **Why it matches:** both systems were built from the same pinned snapshot with the same validation rules, and Postgres was last loaded from that snapshot (one load, at 2026-11-28T12:03:53Z) and had not changed since. Because the numbers agree, there is no timing difference to explain; a later Postgres load would break that.
- **Not compared:** the monthly, category, top-groups and hourly gold queries against Postgres or the dashboard. They ran without errors and the author judged the output plausible; nothing stronger is claimed (the top-groups chart also depends on today's date, so it needs a pinned date to compare). The removed-event path was not exercised either, because no run removed an event.
- **Known differences by design:** dimension ids are not compared (Delta pins them in seed order, Postgres uses identity columns); `event_time` is a string in Delta; silver stops on any rejected row by default, where `load.py` skips and logs it.

### What this does not show

Free Edition is serverless-only with a fair-use quota and no scheduling here, so this is a one-off, manually run layer, not a second production pipeline. It does not replace Postgres, and it makes no live connection to Supabase or Contentful. The gold layer still has the four original dashboard queries; the AI-over-time question exists only in the API and dashboard.

---

# 13. Second warehouse on BigQuery: reconciliation note

> **Status: loaded and tested in BigQuery in December 2026.** The load is idempotent, a deliberately bad load was recovered exactly, and five dbt objects matched a local Postgres row for row. The comparison used a local Postgres loaded from the same file, not Supabase's live marts, so it shows that the SQL translates faithfully, not that the live data agrees. BigQuery is loaded by hand and is not part of the weekly automated run.

Supabase's Postgres stays the source of truth. The BigQuery layer loads a clean snapshot (`events_clean_2026-12-12.json`, 477 events) into the same star schema, using a load script that follows the same safety rules as `load.py`: validation, a half-size guard, soft deletes, and a catch-all group. The same dbt models then build on top. The snapshot is later than the one Databricks used (2026-11-28, 469 events), so the three warehouses hold different data and this section compares behavior, not row counts across them.

### Re-run check (two loads)

| Run | File | Inserted / updated | Rows / distinct / active after |
|---|---|---|---|
| 1 | `events_clean_2026-12-12.json` | 477 / 0 | 477 / 477 / 477 |
| 2 | the same file again | 0 / 477 | 477 / 477 / 477 |

The second run inserted nothing, and the row counts did not change. It reports 477 updated because, like `load.py`, the load rewrites every matched row. The dimension tables held 30 groups, 3 event types and 7 categories after both runs.

### Mart comparison against a local Postgres

The same file was loaded into a throwaway local Postgres, `dbt build --target ci` ran there (42 of 42 passed), and each object's rows were compared with the BigQuery export, value for value.

| Object | Kind | Rows | Match? |
|---|---|---|---|
| `stg_events` | view | 477 | Yes |
| `mart_events_per_month` | table | 18 | Yes |
| `mart_category_type_distribution` | table | 21 | Yes |
| `mart_ai_events_per_month` | view | 18 | Yes |
| `mart_trending_groups` | view | 23 | Yes, and the order matched too |

A first comparison showed 14 name mismatches in `stg_events`. They were not data errors. PowerShell 5.1 read the exporter's output in a different code page and turned characters like the long dash into other letters. After a UTF-8 re-export, all five objects matched.

### Recovery from a bad load

On a scratch copy of the data, I loaded the first 300 events with their names changed on purpose. The half-size guard passed, because it counts rows and not content. The load updated 300 rows and flagged 177 inactive. I then restored the table two ways: from a table snapshot, and from a time-travel copy. Both returned a table with the same checksum as before the bad load, with primary key and defaults intact.

### Cost controls

| Control | Setting | Evidence |
|---|---|---|
| Loader cap, per job | 512 MiB default | The biggest load script billed 130 MiB. With a 50 MiB cap on the scratch dataset, the load was refused and the table was unchanged |
| dbt cap, per job | 128 MiB default | The biggest dbt query billed 40 MiB. With a 10 MiB cap, 6 of 42 steps failed and the rest passed or were skipped. A normal rebuild passed 42 of 42 |
| Budget alert | $5 on this project, with a forecast rule | An alert emails me. It does not stop spending |

BigQuery bills at least 10 MiB for each distinct table a query reads, and a script's cap is one shared budget. A week of testing billed about 5 GiB, roughly 0.5% of the monthly free allowance. A cap protects one job, not the month.

### Access to views

A reader with access to the `analytics` dataset only could query the stored tables but got "Access Denied" on every view, including a view built on another view, because the views read the raw `star` tables. Authorizing the whole `analytics` dataset on `star` fixed it with one entry. The reader still could not query `star` directly, and the fix survived a full dbt rebuild.

### What matched, what differed, and why

- **Matched:** the re-run check, five dbt objects, and the recovery results.
- **Differed:** the BigQuery sandbox blocks the `MERGE` the loader needs, so billing had to be turned on. Each BigQuery job also took about 1.7 seconds, which I did not measure on the other warehouses.
- **Not compared:** Supabase's live marts, which have had weekly loads since 2026-12-12.

### What this does not show

BigQuery is a manual, one-off layer for now. It is not part of the Friday run, and automating it would need keyless authentication from GitHub Actions. I did not test whether replacing a table resets its time-travel history, accented letters next to an AI keyword, whether the authorization survives dropping and recreating `analytics`, a project-wide daily quota, or who receives the budget alert emails. There is no Databricks cost or speed measurement either. The full side-by-side is in [warehouse-comparison.md](warehouse-comparison.md).

---

# 14. Orchestration with Airflow (local)

> **Status: built and tested on my own computer in December 2026.** GitHub Actions is still the only production scheduler. Nothing in this section writes to Supabase.

The weekly job is one short chain, so it does not need Airflow. I built it to learn orchestration: which steps are safe to retry, how to see a failure, and how to reload an old day without damaging current data.

The DAG runs:

`extract → transform → bucket → publish → load (local Postgres and BigQuery) → dbt → reconcile → alert on rejected rows`

The load goes through Kafka (Redpanda): one message per event, with one consumer for each database. With a few hundred events this is more machinery than the job needs. I used it to practice messaging, rejected messages and re-runnable consumers.

| Decision | Why |
|---|---|
| Retry only steps that are safe to run twice | Publishing again would send every message again, so it is never retried |
| Pipeline steps run in containers that get only the credentials they need | A step cannot use a login it was not given |
| A backfill writes into a separate copy | An older snapshot cannot overwrite newer data |
| Reconcile compares both databases | The same events and the same mart values, or the run fails |
| One Discord message per failed task, naming the task but not the error text | Error text can hold a password or an email address |

### The failure drill

I caused three failures on purpose and recovered from each:

| Failure | What happened |
|---|---|
| Bad Contentful token | `extract` failed after three attempts, nothing after it ran, and one alert was sent |
| A row with a group that does not exist | Both databases loaded the three good rows, and the run failed on the rejected one |
| Unreachable database | That database's load failed after three attempts. The messages waited and were loaded on recovery |

The first attempt at the rejected-row drill found a real bug. A step printed its result and a log line to two output streams, the log line arrived last, and Airflow passed it to the next step instead of the result. The alerts named the wrong task. Sending both to one stream fixed it, and a test covers it.

**What this does not show:** Airflow running on an always-on server. It also mounts the Docker socket, which gives the scheduler control of the machine. That is acceptable for learning on one computer, not for production. Details are in [runbook.md](runbook.md) and [scheduler-decision.md](scheduler-decision.md).

---

# 15. BI charts and a weekly summary

I built dashboards and a weekly summary task on the BigQuery marts. Both run on my own computer.

**Charts.** Metabase shows AI events per month, events per month, and events by category and type. It reads BigQuery through a service account that can run queries and read one dataset. Reading a mart worked; creating a table and reading the raw tables were both refused. Unlike the rest of the BigQuery work, this connection needs a key file, which is uploaded into Metabase and then deleted from disk.

**Checking the numbers.** On 2026-12-31 I loaded one snapshot into BigQuery and into an empty local database, then compared the marts with the API the dashboard reads. Both sides held the same 486 events, and all 19 numbers (total events, and AI events for each of 18 months) matched, with no difference allowed ([full output](evidence/reconciliation-2026-12-31.md)). This is not a comparison with Supabase's live data.

**Weekly summary.** A task in the Airflow DAG covers the last full Monday to Sunday, Memphis time:

- It runs only after reconcile succeeds.
- It writes to a private local bucket with its own key, which was refused on the snapshot bucket.
- It fails, and writes nothing, if the text looks like it holds an email address. A test proves this against a fake bucket.
- Running it again for the same week replaces the same file.

The DAG is scheduled for Mondays at 10:00 AM. At 9:00, Windows Task Scheduler runs a check and posts to Discord whether everything is ready. It sits outside Docker on purpose, because Airflow cannot report that Docker is off.

**One lesson:** the first real run of the report was green and the report was empty, because that week had no events. A green task shows the code ran, not that the output is worth publishing.

**Costs.** A daily query quota on the BigQuery project blocks new queries at the limit, and a budget alert only warns. I did not test the quota by exceeding it.

**What this does not show:** no scheduled run has been recorded here yet, no summary has been published, and nothing shows that anyone uses the charts or the summary. More in [bi-and-reporting.md](bi-and-reporting.md).

---

# Technical appendix

The sections below are for readers who want implementation-level detail.

## Data audit

The first audit covered 435 entries from the 2026-10-29 snapshot. The latest snapshot has 469 events; the "latest run" counts below come from the earlier 450-event run.

- **Event type:** 6 distinct values where 3 were expected. 38 of 435 rows (about 9%) needed normalization. The latest run standardized 39 values.
- **Event category:** 9 distinct values where 7 were expected. `WORKSHOP` and `Tech TalkNetworking` (two categories run together) were the errors. I mapped the second to "Tech Talk", a judgment call I documented.
- **Time:** 41 distinct representations in the first audit, 30 after normalizing to `HH:MM`. The latest run standardized 18 values.
- **Groups:** 30 source groups, all used. 410 of 450 events (91.1%) have a real group.
- **RSVP:** 424 URLs and 16 `TBD` values, so attendance analytics were removed from the design.
- **Repeated names:** 3 pairs of events shared a name and date but had different IDs. I confirmed they are separate events and kept all of them.

## Warehouse schema

| Table | Rows | Purpose |
|---|---|---|
| `fact_events` | 469 | One row per event |
| `dim_event_type` | 3 | In-Person, Virtual, Hybrid |
| `dim_event_category` | 7 | Networking, Tech Talk, Workshop, Entrepreneur, Conference, Hackathon, AI |
| `dim_group` | 30 | Community groups plus the catch-all flag |
| `dim_date` | 3,774 | Calendar days from 2025-09-01 to 2035-12-31 |

## API

| Endpoint | Purpose |
|---|---|
| `GET /events` | Paginated events with optional filters |
| `GET /events/search` | Events filtered by name or description, group, category and month (built for the MCP server) |
| `GET /events/{event_id}` | Single event |
| `GET /stats/events-per-month` | Monthly event counts |
| `GET /stats/ai-events-per-month` | Per month: all events, AI events (category or name keyword), AI share, keyword-only count, upcoming flag |
| `GET /stats/security-events-per-month` | Per month: MemSec events and other groups' security events, plus the most active other group |
| `GET /stats/events-per-category` | Category counts |
| `GET /stats/events-per-hour` | Event counts by start hour |
| `GET /trending/groups` | Active groups over a recent window |
| `GET /trending/categories` | Active categories over a recent window |
| `GET /health` | Database connectivity check |

The API returns a deliberately small event shape because the dashboard and the MCP server are its only consumers.

## Problems I hit

### Contentful returned a 401
The Space ID was correct, so I tested the credentials separately from the request. The cause was the wrong token type: the Content Delivery API only accepts its own token.

### pandas converted group IDs to decimals
Because the group column had gaps, pandas turned integer IDs into floats such as `9.0`, which would break the join to the group table. I converted the column to a nullable integer type, and the loader converts it to a whole number before writing.

### The project brief didn't match the data
The brief described 435 entries, history from October 2024, and sparse group data. The data had more than 440 entries from September 2025, with a group ID on every event and 40 using the catch-all. The design follows the measured data, not the brief.

### `updated_at` wasn't useful for recency
A bulk edit made 298 of 440 records share one `updated_at` date, so I used `created_at` instead.

### Supabase connection details
GitHub Actions runners are IPv4-only, so I used the Supabase session pooler, which needs a username that includes the project reference (`postgres.<project-ref>`). The read-only API user follows the same pattern.

### `MERGE` blocked in the BigQuery free sandbox
The loader's upsert is DML, which the sandbox does not allow, so I turned on billing.

### A BigQuery snapshot needs one more permission
Setting an expiry needs `deleteSnapshot`, which the `dataEditor` role lacks. The owner takes the snapshot, and the loader restores it.

### PowerShell garbled non-ASCII characters in exports
The data was fine. Setting UTF-8 and writing files with `Out-File -Encoding utf8` fixed it.

