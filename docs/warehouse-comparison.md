# Warehouse comparison: Supabase's Postgres, Databricks and BigQuery

## Bottom line

I loaded the same kind of data, about 470 Memphis tech events, into three warehouses and compared how each one behaves. BigQuery is the newest.

- **It works.** The BigQuery loader follows the same safety rules as the Postgres loader. A second identical load inserted 0 rows. The same dbt models ran there with 42 of 42 tests passing, and five reports matched a local Postgres row for row.
- **The most useful findings were about the platform, not the SQL:** what it bills, what it blocks, who can read a view, and how to recover from a bad load.
- **My recommendation:** keep Supabase's Postgres for the live app. Treat BigQuery as a pay-per-query analytics copy. Treat Databricks as a lakehouse learning layer. The reasons and the limits are below.
- **What is not proven** is listed at the end, so nobody has to guess.

## How to read this page

Every claim carries one tag:

- **[observed]**: I saw it while doing the BigQuery work (December 2026).
- **[repo]**: already recorded in this repository, such as the Databricks run or the schema docs.
- **[not measured]**: nobody measured it, so this page does not guess.

Two limits apply to everything below:

- **The three copies hold different data.** BigQuery has the 2026-12-12 snapshot (477 events). Databricks has the 2026-11-28 snapshot (469 events). Supabase's Postgres has had Friday loads since. So this page compares *behavior*, not row counts across warehouses.
- **The data is small.** Nothing here says how any of them behaves at large scale.

## Side by side

| Topic | Supabase's Postgres | Databricks (Free Edition) | BigQuery |
|---|---|---|---|
| Role | Production: the API and dashboard read it [repo] | Learning layer, run once by hand on 2026-11-29 [repo] | Second warehouse, loaded by hand [observed] |
| Free-tier limits | [not measured] | Serverless only, fair-use quota, one small SQL warehouse, non-commercial [repo] | The free sandbox blocks `MERGE`, so billing had to be on. Queries are free up to 1 TiB a month [observed] |
| Access control | A database URL kept as a secret [repo] | Workspace sign-in, uploads by hand [repo] | No key files. One limited service account per job, reached by impersonation [observed] |
| Re-run of the same file | 0 inserted, N updated [repo] | 0 inserted, 440 updated [repo] | 0 inserted, 477 updated [observed] |
| Recovery from a bad load | [not measured] | [not measured] | Snapshot restore and time-travel restore both returned the exact original [observed] |
| Cost controls | Not applicable | Quota set by Databricks [repo] | Per-job bytes-billed caps, a $5 budget alert with a forecast rule [observed] |
| Views over raw tables | A read-only role [repo] | [not measured] | Views fail for a reader until the dataset is authorized [observed] |
| dbt models | 42 of 42 pass, run against a local Postgres [observed] | Not applicable | 42 of 42 pass [observed] |
| In the Friday automated run | Yes [repo] | No [repo] | No, loads and snapshots are manual [observed] |

## What the BigQuery work showed

Each finding ends with what I would do because of it.

**1. The free sandbox cannot run this loader.** The loader upserts with `MERGE`, which is DML, and the sandbox blocks DML. Turning on billing fixed it. About 5 GiB was billed in a week, roughly 0.5% of the monthly free allowance. [observed]
*So what:* read the platform's limits before designing around a feature.

**2. A cost cap protects one job, not the month.** A job over its cap is refused before it runs.
- BigQuery bills at least 10 MiB for each distinct table a query reads. A view over four tables needs about 40 MiB even when the data is tiny.
- A script's cap is one shared budget. When earlier statements use it up, the next one fails with "0 bytes left".
- Proof: dbt with a 10 MiB cap failed 6 of 42 steps (the multi-table ones). The loader with a 50 MiB cap on a scratch dataset was refused, and the table's fingerprint did not change.
- A budget alert only sends an email, sometimes hours late. It never stops spending. [observed]

*So what:* use both. Caps stop a bad query, and alerts tell you about a slow leak.

**3. A row-count guard does not catch wrong content.** The loader refuses a file that looks too small. A load with wrong names passed that guard, and the soft-delete step flagged 177 events inactive. A table snapshot and a time-travel copy both restored the exact original. A snapshot with an expiry needs the `deleteSnapshot` permission, which the `dataEditor` role lacks, so the owner takes the snapshot and the loader restores it. [observed]
*So what:* guards, backups and recovery are three layers. Test each one separately.

**4. A view is only readable if its tables are.** A reader with access to `analytics` could read the stored tables but got Access Denied on every view, including a view over a view. One entry that authorizes the whole `analytics` dataset on `star` fixed both. The reader still could not read `star` directly, and the fix survived a full dbt rebuild. [observed]
*So what:* a read-only account for dashboards needs `dataViewer` on `analytics` and the authorization, and nothing on the raw tables.

**5. The marts matched.** Five BigQuery objects matched a local Postgres row for row (477, 18, 21, 18 and 23 rows). Both were loaded from the same file. This is not a comparison with Supabase's live marts. [observed]
*So what:* it proves the SQL translation is faithful, not that the live data agrees.

**6. Each BigQuery job has overhead.** A dbt job took about 1.7 seconds. I did not measure the other warehouses, so this is not a comparison. [observed]

## Decision criteria

| If you need... | Choose | Why |
|---|---|---|
| A live app with fast, small queries | Supabase's Postgres | It is already wired to the API and has no per-query billing [repo] |
| Analytics on a copy, with pay-per-use cost | BigQuery | Billing by bytes read, with caps and snapshots [observed] |
| To practice lakehouse tools | Databricks | Free Edition limits keep it out of automation [repo] |

What would change my mind: much larger data, many analysts querying at once, or a need for scheduled BigQuery runs would make BigQuery's case stronger. A need for low-latency queries would weaken it. None of these were tested.

## How this was built

I worked in three phases per step: diagnose (read only), propose (describe exactly what will change), then implement and verify, with my approval between phases. I ran every cloud command myself. An AI assistant helped me write and explain code, and I made the design decisions. Temporary test accounts and datasets were removed afterward.

## Evidence in this repository

- Loader: [`bq_load.py`](../bq_load.py), with [`sql/bigquery/load_events.sql`](../sql/bigquery/load_events.sql) and [`create_tables.sql`](../sql/bigquery/create_tables.sql)
- Loader tests: [`tests/test_bq_load.py`](../tests/test_bq_load.py), [`tests/test_bq_load_live.py`](../tests/test_bq_load_live.py), and a test that fails if a key file is committed, [`tests/test_no_gcp_keys.py`](../tests/test_no_gcp_keys.py)
- dbt on BigQuery: [`dbt/macros/portable.sql`](../dbt/macros/portable.sql) and [`dbt/profiles.yml`](../dbt/profiles.yml)
- Row-for-row check: [`scripts/reconcile_marts.py`](../scripts/reconcile_marts.py)
- Usage and cost: [`sql/bigquery/cost_report.sql`](../sql/bigquery/cost_report.sql)

## Smaller traps

- **Windows exports.** `bq` writes one code page and PowerShell 5.1 reads another, so the long dash in event names turned into other letters. The data was fine. Setting UTF-8 and using `Out-File -Encoding utf8` fixed it. `bq` also writes some emoji as `\U0001d475`, which is not valid JSON, so the reconciliation script repairs it. [observed]
- **`groups` is a reserved word in BigQuery SQL.** Alias it. [observed]
- **The local `test_run_summary` test writes into the local snapshot bucket.** A second run on the same day warns. [observed]

## Not tested

- Whether replacing a table resets its time-travel history.
- Names with accented letters next to an AI keyword, in the regex translation.
- Whether the authorization survives dropping and recreating `analytics`.
- A project-wide daily query quota.
- Who receives the budget alert emails.
- Databricks cost and speed, any warehouse's query speed apart from BigQuery's job overhead, and any comparison against Supabase's live marts.

## How to repeat it

Run the loader with `bq_load.py`, build the models with `dbt build --target bigquery`, compare with `scripts/reconcile_marts.py`, and read usage with `sql/bigquery/cost_report.sql`. Environment variables are listed in `.env.example`.
