# Databricks lakehouse layer (Free Edition)

Loads the weekly **clean JSON snapshot** into Databricks as bronze, silver and gold Delta tables. The point is to show lakehouse skills (Databricks, PySpark, Delta Lake, SQL) on data the Postgres pipeline already produces.

**Status: run once in Databricks Free Edition on 2026-11-29.** The bronze and silver notebooks and the gold count checks ran, and the counts matched Postgres (see the reconciliation note in [docs/case-study.md](../docs/case-study.md)). The four dashboard queries ran without errors but were not compared against Postgres. Not verified: the removed-event path (`is_active = false`), and `tools/local_verify.py` (never run). The first run also found one bug, since fixed: `CHECK` constraints cannot go inside `CREATE TABLE` on Databricks.

The Postgres pipeline stays the source of truth and is unchanged. Nothing here connects to Supabase, Postgres or Contentful, and nothing here is run by CI or shipped in the Docker image.

## What is here

| Path | What it is |
|---|---|
| `notebooks/01_bronze_load.py` | Loads one snapshot as-is (all STRING) plus `_ingested_at`, `_source_file`, `_snapshot_id`. |
| `notebooks/02_silver_merge.py` | Typed, validated star schema (same tables/columns as Postgres) built with `MERGE INTO` on `event_id`. |
| `notebooks/03_gold_queries.sql` | The dashboard questions and the count checks, in Delta SQL. |
| `reconcile/postgres_counts.sql` | Read-only SELECTs **you** run in the Supabase SQL editor. Same output shape as the gold count checks. |
| `tools/snapshot_stats.py` | Runs locally (stdlib only): sha256, counts, and the expected inserted/updated numbers for a sequence of loads. |
| `tools/local_verify.py` | Optional. Runs the notebook logic on local Spark + open-source Delta. Not Databricks. See "Local verification". |

Notebooks are in Databricks source format (`# Databricks notebook source` / `# COMMAND ----------`), so **Import** in the workspace UI turns each file into a notebook.

## Databricks Free Edition limits that shape this design

Checked against the official docs on **2026-11-28**. The pages were read in full; where a page does not say something, it is listed as "not stated", not guessed.

| Topic | What the docs say | Source |
|---|---|---|
| Compute | Serverless only; custom compute is not supported. Notebook serverless compute has limited size and usage. | [Free Edition limitations](https://docs.databricks.com/aws/en/getting-started/free-edition-limitations) (page dated 2026-11-16) |
| Quota | Fair-use policy, no numeric daily quota published. If exceeded, compute is shut down for the rest of the day (in extreme cases the rest of the month); data and settings are kept. LinkedIn verification can raise some limits. | same |
| Outbound internet | Restricted to a limited set of trusted domains (no list published). | same |
| SQL warehouse | One, 2X-Small. | same |
| Jobs | Max 5 concurrent job tasks per account. (Scheduling and orchestration are out of scope here.) | same |
| Languages | R and Scala are not supported. | same |
| Storage | Custom workspace storage locations are not supported. One workspace and one metastore per account. | same |
| Terms | Non-commercial use only. Inactive accounts may be deleted after a prolonged period (no threshold given). No SLA or support policy. | same |
| Serverless constraints | "Only Spark Connect APIs are supported. Spark RDD APIs are not supported." `sparkContext` is not mentioned either way. Global temp views and `df.checkpoint()` are not supported. Access to DBFS is limited; use volumes. Default session time zone is UTC. | [Serverless compute limitations](https://docs.databricks.com/aws/en/compute/serverless/limitations) (page dated 2026-11-23) |
| Files | Upload through the UI to a Unity Catalog volume (needs `WRITE VOLUME`, `USE SCHEMA`, `USE CATALOG`); 5 GB UI limit. | [Work with files in volumes](https://docs.databricks.com/aws/en/ingestion/file-upload/upload-to-volume) (page dated 2026-11-10) |
| MERGE | `WHEN NOT MATCHED BY SOURCE` is documented for Databricks Runtime 12.2 LTS and above (serverless not mentioned). Duplicate source matches raise `DELTA_MULTIPLE_SOURCE_ROW_MATCHING_TARGET_ROW_IN_MERGE`. | [MERGE INTO](https://docs.databricks.com/aws/en/sql/language-manual/delta-merge-into), [MERGE guide](https://docs.databricks.com/aws/en/delta/merge) |
| MERGE metrics | `DESCRIBE HISTORY` MERGE metrics: `numSourceRows`, `numTargetRowsInserted`, `numTargetRowsUpdated`, `numTargetRowsDeleted`, `numTargetRowsCopied`, `numOutputRows`. The docs do not say whether unchanged matched rows count as updated, and no page documents result columns of the MERGE statement itself. | [History operation metrics](https://docs.databricks.com/aws/en/tables/history-schema) |

**Not stated in the docs (so not assumed):** whether the Databricks CLI, REST API, personal access tokens or Databricks Connect work on Free Edition, and the default catalog and schema names. This design uses the workspace UI only, and the catalog and schema are parameters.

Consequences for the design: the snapshot cannot be pulled from GitHub or Supabase, so you upload it; there is no `sparkContext` or RDD use anywhere; ids and results are printed rather than scheduled.

## Design in brief

**Bronze** is append-only per snapshot. Re-loading the *same* snapshot (same file name and sha256) replaces only that snapshot's rows, so bronze never holds two copies of one snapshot. Silver reads one snapshot: the id you give it, or by default the most recently ingested one.

**Silver** mirrors `load.py`:

| Behavior | Postgres (`load.py`) | Silver |
|---|---|---|
| Upsert key | `ON CONFLICT (event_id) DO UPDATE` (all non-key columns, `is_active = true`, `loaded_at = now()`) | `MERGE INTO ... ON event_id`, `WHEN MATCHED THEN UPDATE` with the same columns |
| Re-run of the same file | 0 inserted, N updated | Same logic: unconditional update of matched rows. Whether Databricks *reports* N updated is for your run to show. |
| Removed events | `is_active = false`, never deleted | `WHEN NOT MATCHED BY SOURCE AND is_active THEN UPDATE SET is_active = false` |
| Half-size guard | Abort if the file has under 50% of the active events | Same, before the MERGE |
| Catch-all group | blank `group_id` becomes 29 ("Random Group") | Same; unknown group ids fail the run |
| Duplicate `event_id` | Hard error | Hard error before the MERGE |
| Rejected rows | Logged and skipped; the Actions run turns red | Written to `silver_rejected_rows`. **Default stops the run** (`FAIL_ON_REJECTS = True`), which is stricter. With `False` they are skipped, but their ids would then be treated as removed, because a MERGE source cannot carry "present but rejected" ids. |
| Transactions | One transaction for everything | Per-table Delta commits only. A failure partway leaves earlier tables merged; a re-run is safe because every write is idempotent. |
| Dimension ids | Identity columns | Pinned in seed order (In-Person 1, Virtual 2, Hybrid 3; categories 1 to 7). Compare by name, not id. |
| `event_time` | `time` | `STRING` `'HH:MM'` (no reliance on a TIME type) |
| Foreign/primary keys | Enforced | Not declared. `NOT NULL` and `CHECK` constraints are declared; keys and foreign keys are asserted in the notebook and fail the run. |

**Gold** is plain SQL SELECTs ported from `api/db.py`. Like the API, the dashboard queries do not filter on `is_active`; the count checks report active and inactive events separately.

## Setup and run steps (all manual, in your workspace)

1. **Create the workspace.** Sign up for Databricks Free Edition. In **Catalog Explorer**, note the catalog and schema you will use (the docs do not state the defaults; create a schema such as `memphis_events` if you prefer).
2. **Create a volume** in that schema (Catalog Explorer, schema, Create, Volume), for example `snapshots`.
3. **Upload the snapshots** (New, Add or upload data, Upload files to a volume):
   - `events_clean_2026-11-07.json` (the earlier file, for the three-run test)
   - `events_clean_2026-11-28.json` (the pinned snapshot)
4. **Import the notebooks:** in the workspace sidebar choose Import and select the three files in `notebooks/`.
5. **Edit the parameter cell** at the top of each notebook (`NAMESPACE`, `SNAPSHOT_PATH`; for the SQL notebook, the two `USE` lines). Each notebook stops with a clear message while a `<your_...>` placeholder remains.
6. **Run the three loads in this order.** Each load is notebook 01 then notebook 02, and notebook 01's `SNAPSHOT_PATH` changes for the third load:

   | Run | `SNAPSHOT_PATH` in notebook 01 | Expected (compute with `snapshot_stats.py runs`) |
   |---|---|---|
   | 1 | the 2026-11-07 file | inserts every row of that file |
   | 2 | the 2026-11-07 file again | 0 inserted, all rows updated |
   | 3 | the 2026-11-28 file (pinned) | inserts the ids only in the pinned file, updates the ids in both |

   Copy the "report" printout of notebook 02 after each run (it prints the raw `operationMetrics` next to the independent ID-diff expectation), and the `silver_run_log` table.
7. **Run notebook 03** after run 3. Copy the count-check result set.
8. **Run `reconcile/postgres_counts.sql`** in the Supabase SQL editor and copy its result, including the two `postgres_*_loaded_at_utc` rows.
9. **Run the local stats tool** (no database needed) and copy its output:
   ```powershell
   python databricks/tools/snapshot_stats.py stats "<path>\events_clean_2026-11-28.json"
   python databricks/tools/snapshot_stats.py runs "<path>\events_clean_2026-11-07.json" "<path>\events_clean_2026-11-07.json" "<path>\events_clean_2026-11-28.json"
   ```
10. **Fill in the placeholders** in the reconciliation note in [docs/case-study.md](../docs/case-study.md).

## Pinned snapshot

| | |
|---|---|
| File | `events_clean_2026-11-28.json` (from the Friday 2026-11-27 scheduled run; the file date is the runner's UTC date) |
| sha256 | `ea9a221cef9ea6da1ac7fd5362a672f12012964bad80166de07746d71a030f81` |
| Run summary | 469 events, 429 with a real group, 40 catch-all, 2025-09-05 to 2026-12-29, 0 rejected, no duplicate ids |

The earlier README numbers (450 events and so on) come from an older snapshot and are not targets.

## Reconciliation caveats

- **Timing.** Postgres can change after a snapshot is taken (the next scheduled run is Friday night 2026-12-04, Central). Record the snapshot file name and sha256 *and* the Postgres load time (`postgres_max_loaded_at_utc`) with the comparison, and explain any difference that comes from timing.
- **Inactive events.** Counts are over active events (`is_active = true`); inactive events are reported separately in both systems.
- **Top-groups query.** It depends on today's date; pin it with a `DATE` literal when comparing against a specific day.
- **Dimension ids** differ between systems; compare names.

## Local verification (optional, and what it can prove)

`tools/local_verify.py` runs the notebooks' PySpark and the gold SQL on **local Spark with open-source Delta Lake** and checks them against `snapshot_stats.py`: the three-run test, the gold count checks, and negative tests (duplicate id, rejected row, unknown group, half-size guard).

- It can show the validation logic, the MERGE logic and the SQL behave as intended on open-source Delta.
- It cannot show anything about serverless limits, Unity Catalog, volumes, Databricks's reported MERGE metrics, or Free Edition. It is **not** a Databricks result.
- Needs `pyspark` and `delta-spark` in a throwaway virtual environment outside this repo (they are not project requirements), Java 17 or newer, and on Windows a `HADOOP_HOME` containing `winutils`. Linux, macOS or WSL need no winutils.

**Status: this script has not been run.** An attempt on the author's Windows machine stopped because `HADOOP_HOME` is not set; winutils is a separate binary download that was deliberately not fetched. Treat the script as unverified, and expect it may need fixes on its first run.

## Troubleshooting

- *"Edit the PARAMETERS cell first"*: a `<your_...>` placeholder is still in place.
- *Cannot read the file for the sha256*: paste the hash into `SNAPSHOT_SHA256` in notebook 01 (compute it with `snapshot_stats.py stats`).
- *"Only PRIMARY KEY and FOREIGN KEY constraints are currently supported"* when creating `fact_events`: found on the first real run. `CHECK` constraints cannot go inside `CREATE TABLE` there, so notebook 02 adds them afterwards with `ALTER TABLE ... ADD CONSTRAINT` (re-run safe). Re-import or re-paste the updated notebook 02, then run it again; tables already created are left alone.
- *`MERGE ... NOT MATCHED BY SOURCE` rejected by the workspace*: the docs do not promise it on serverless, so report the exact error rather than working around it silently.
- *Duplicate `event_id` or half-size guard errors* are intentional stops; read the message.
