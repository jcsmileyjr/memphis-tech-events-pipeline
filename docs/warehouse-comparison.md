# Warehouse comparison: Supabase's Postgres, Databricks and BigQuery

This page compares the three places this pipeline's event data lives. It is the write-up for ticket B1 (BigQuery as the second warehouse).

## Read this first

- **Source tags.** Every claim carries one tag.
  - **[observed]**: seen while doing ticket B1 (BigQuery work, December 2026).
  - **[repo]**: already recorded in this repo (the Databricks run, the schema docs, `load.py`).
  - **[not measured]**: nobody measured it, so this page does not guess.
- **The three copies are not the same data.** BigQuery holds the 2026-12-12 snapshot (477 events). Databricks holds the 2026-11-28 snapshot (469 events). Supabase's Postgres has had Friday loads since. So this page compares *behavior*, not row counts across warehouses.
- **The data is small** (about 470 events). Nothing here says how any warehouse behaves at large scale.
- **Names.** "Supabase's Postgres" is the production warehouse. "The local Postgres" and "the throwaway CI Postgres" are test copies.

## Side by side

| Topic | Supabase's Postgres | Databricks (Free Edition) | BigQuery |
|---|---|---|---|
| Role | Production. The API and dashboard read it. [repo] | Learning layer. Run once by hand on 2026-11-29. [repo] | Second warehouse. Loaded by hand. [observed] |
| Free tier and limits | Not re-checked in B1. [not measured] | Serverless only, a fair-use quota with no published number, one 2X-Small SQL warehouse, non-commercial use. [repo] | The sandbox (no billing) blocks MERGE and other DML, so the loader cannot run there. Billing had to be turned on. Queries are free up to 1 TiB a month. [observed] |
| Auth | A database URL in a secret. [repo] | Signed in to the workspace. Uploads by hand. [repo] | No key file. Service accounts reached by impersonation, with narrow dataset-level roles. [observed] |
| How a load works | `load.py`: validate, upsert in one transaction, half-size guard, soft deletes. [repo] | Notebooks: bronze, silver MERGE, gold queries. [repo] | `bq_load.py`: the same validation, two staging load jobs, then one transactional MERGE script. [observed] |
| Half-size guard and soft deletes | Yes. [repo] | Soft-delete path not exercised. [repo] | Ported and covered by tests. In the scratch bad-load test, the soft-delete path flagged 177 events inactive and the guard did not block it. [observed] |
| Re-run of the same file | 0 inserted, N updated. [repo] | 0 inserted, 440 updated. [repo] | 0 inserted, 477 updated. [observed] |
| Recovery from a bad load | Not part of B1. [not measured] | Not tested. [not measured] | A table snapshot and a time-travel copy both restored the exact original (matching fingerprint). [observed] |
| Cost controls | Not applicable. [repo] | Quota set by Databricks. [repo] | A per-job bytes-billed cap in the loader and in dbt, plus a $5 budget alert. [observed] |
| Views and read access | A read-only role. [repo] | Not tested. [not measured] | A view over `star` fails for a reader who has `analytics` only. Authorizing the `analytics` dataset on `star` fixes it. [observed] |
| dbt models | 42 of 42 pass (run against a local Postgres in B1). [observed] | Not applicable. | 42 of 42 pass. [observed] |
| Speed of one query | Not measured. | Not measured. | About 1.7 seconds per dbt job. [observed] |
| Friday GitHub Actions run | Loads, then runs dbt. [repo] | Not included. [repo] | Not included. Loading and snapshots are manual. [observed] |

## What the BigQuery work showed

**1. The free sandbox cannot run this loader.** MERGE is DML, and the sandbox blocks DML. Turning on billing fixed it. Cost stayed tiny: about 5 GiB billed in a week, roughly 0.5% of the monthly free tier. [observed]

**2. A cap protects one job, not the month.** A job that would read more than its cap is refused before it runs.
- BigQuery bills at least 10 MiB for every distinct table a query reads. A view over four tables needs about 40 MiB, even when the data is tiny.
- A script's cap is one shared budget. When an earlier statement uses it up, the next one fails with "0 bytes left".
- Proof: dbt with a 10 MiB cap failed 6 of 42 (the multi-table ones). The loader with a 50 MiB cap on the scratch dataset was refused, and the table's fingerprint did not change.
- A budget alert only sends an email, hours late. It never stops spending. [observed]

**3. Recovery works, but a bad load can look fine.** A load whose rows are wrong (names changed) passes the half-size guard, because the guard counts rows, not content. Snapshot restore and time-travel restore both returned the exact original. A snapshot with an expiry needs the `deleteSnapshot` permission, which `dataEditor` does not include, so the owner takes the snapshot and the loader restores it. [observed]

**4. A view is only as readable as the tables under it.** A reader with `analytics` access could read the stored tables but got Access Denied on every view, including a view over a view. One entry on `star` that authorizes the whole `analytics` dataset fixed both views. The reader still could not read `star` directly, and the fix survived a full dbt rebuild. This is what ticket B4's read-only account needs. [observed]

**5. A Windows trap with exports.** `bq` writes one code page and PowerShell 5.1 reads another, so characters like the long dash turned into other letters. The comparison flagged 14 names. The fix is UTF-8 settings plus `Out-File -Encoding utf8`, never `>`. `bq` also writes some emoji as `\U0001d475`, which is not valid JSON, so the reader in `scripts/reconcile_marts.py` repairs it. [observed]

**6. The marts matched.** Five BigQuery objects matched a local Postgres row for row (477, 18, 21, 18 and 23 rows). The check used the same file loaded into both, not Supabase's live marts. [observed]

## When I would use which (opinion, not a measurement)

- **Supabase's Postgres** for the live app. It is simple, fast on small data and already wired to the API.
- **BigQuery** as a pay-per-query analytics copy, once the cost caps and the authorized view are in place. Its per-job delay and 10 MiB minimum make it a poor fit for a busy app.
- **Databricks** as a learning layer for lakehouse skills. The Free Edition limits keep it out of automation.

## Not tested

- Whether replacing a table resets its time-travel history.
- Names with accented letters next to an AI keyword, in the regex translation.
- Whether the authorization survives dropping and recreating `analytics`.
- A project-wide daily query quota.
- Databricks cost and speed, and any comparison against Supabase's live marts.
- Whether the budget alert's recipients and forecast rule are set up as intended (the forecast alert is missing).

## How to repeat it

- Loader: `bq_load.py`, with `sql/bigquery/load_events.sql` and `create_tables.sql`.
- dbt: `dbt build --target bigquery` (see `dbt/profiles.yml` and `.env.example`).
- Row-for-row check: `scripts/reconcile_marts.py`.
- Usage and cost: `sql/bigquery/cost_report.sql`.
