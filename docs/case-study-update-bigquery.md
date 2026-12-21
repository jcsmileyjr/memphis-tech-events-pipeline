# Case study update: BigQuery and dbt

Handoff file for the repo that hosts https://memphistechscene.com/data-pipeline. Nothing here is on the page yet.

**How to use it.** Part A is a new section to paste after section 12. Part B lists the edits to other sections, each with its insertion point and the exact text. I only had a summary of the live page, not its exact wording, so Part B says "add after..." and does not give find-and-replace text. Match the page's heading levels, bullet style and table format when pasting. Section 13's layout copies section 12 on purpose.

Every number below comes from the BigQuery work done in December 2026 and the repo's own records. Nothing was estimated.

---

## Part A: new section

## 13. Second warehouse on BigQuery: reconciliation note

**Status: loaded and tested in BigQuery in December 2026.** The load is idempotent, a deliberately bad load was recovered exactly, and five dbt objects matched a local Postgres row for row. The comparison used a local Postgres loaded from the same file, not Supabase's live marts, so it shows that the SQL translates faithfully, not that the live data agrees. BigQuery is loaded by hand and is not part of the weekly automated run.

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

BigQuery is a manual, one-off layer for now. It is not part of the Friday run, and automating it would need keyless authentication from GitHub Actions. I did not test whether replacing a table resets its time-travel history, accented letters next to an AI keyword, whether the authorization survives dropping and recreating `analytics`, a project-wide daily quota, or who receives the budget alert emails. There is no Databricks cost or speed measurement either. The full side-by-side is in `docs/warehouse-comparison.md` in the repository.

---

## Part B: edits to other sections

**1. What this demonstrates.** Add one bullet:

> Cloud warehouses: a second warehouse on BigQuery with an idempotent load, tested recovery from a bad load, per-job cost caps and least-privilege service accounts. See section 13.

**2. Architecture (section 3).** Add a short dbt paragraph and a stack line.

Stack list, add: `BigQuery: second warehouse, loaded by hand`.

Paragraph:

> **dbt marts.** Five dbt models (one staging view and four marts, two of them tables and two views) build on the star schema in a separate `analytics` schema, with 37 data tests. They run in CI against a throwaway Postgres and weekly in production against Supabase after a green load. The same models also run on BigQuery through portable macros, so one set of SQL serves both warehouses.

**3. Reliability and data integrity (section 5).** Add under "Protecting against bad extracts":

> The half-size guard counts rows, not content. A load with wrong names passes it. That is why I tested recovery separately, from a snapshot and from time travel, in BigQuery (section 13).

**4. Automation and CI/CD (section 6).** Add one sentence:

> The BigQuery load and its snapshots are not part of the weekly run. They are manual for now.

**5. Engineering decisions that mattered (section 8).** Add three decisions, as H3 headings with a short paragraph each:

- **No key files.** Each job has its own service account with the smallest roles that work, reached by impersonation. A test fails if a key file is committed.
- **Caps per job, plus an alert.** A cap refuses a too-large query before it runs. An alert only emails me. I use both.
- **Authorize the dataset, not each view.** One entry lets every view in `analytics` read the raw tables for a reader who cannot read them directly.

**6. How I worked with AI (section 9).** Add one bullet:

> For the BigQuery ticket I worked in three phases per step: diagnose (read only), propose (describe the exact change), then implement and verify, with my approval between phases. I ran every cloud command myself, and the assistant never created or changed anything in Google Cloud.

**7. What I learned (section 10).** Add:

> **Guards, backups and recovery are three layers.** A guard that counts rows missed bad content. I only learned that by loading bad data on purpose.
>
> **A cost cap is not a budget.** A cap protects one job. An alert warns about the month. Neither is the other.

**8. Limitations and next steps (section 11).**

Limitations, add:

- BigQuery is loaded by hand and is not part of the weekly run.
- The BigQuery marts were reconciled against a local Postgres, not Supabase's live marts.

"Next", add:

- A read-only BigQuery account for the dashboard, using the authorized dataset.
- Automating the BigQuery load and snapshots, which needs keyless authentication from GitHub Actions.

**9. Technical appendix, "Problems I hit".** Add three short entries:

- **`MERGE` blocked in the free sandbox.** The loader's upsert is DML, which the sandbox does not allow, so I turned on billing.
- **A snapshot needs one more permission.** Setting an expiry needs `deleteSnapshot`, which the `dataEditor` role lacks. The owner takes the snapshot, and the loader restores it.
- **PowerShell garbled non-ASCII characters in exports.** The data was fine. Setting UTF-8 and writing files with `Out-File -Encoding utf8` fixed it.

**10. Title and results at a glance.** No change. The title's 469 events refers to the Postgres snapshot, and section 13 says plainly that BigQuery holds a later one (477). If you want, add a stat to "Results at a glance": "2 warehouses, 42 of 42 dbt tests".
