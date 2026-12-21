# Website update: `content.ts` blocks

Paste-ready TypeScript for `src/app/data-pipeline/content.ts` in the website repo. It matches `docs/case-study.md` on this branch. The renderer in `page.tsx` already supports every block type used here (`p`, `h3`, `ul`, `table`, `callout`, `img`, `dl`), so `page.tsx` needs no changes.

**Order of work:** 1. hero fields, 2. the diagram, 3. section edits, 4. new section 13, 5. appendix, 6. check.

---

## 1. Hero fields (top of the file)

Replace `subtitle`:

```ts
export const subtitle = "Python ETL → PostgreSQL + BigQuery warehouses → dbt → FastAPI → Next.js dashboard → GitHub Actions → Docker";
```

Add a third string to `intro`:

```ts
export const intro: string[] = [
    "I built an automated data pipeline that turns 469 Memphis Tech Scene event listings from a publishing CMS into a clean, queryable PostgreSQL warehouse, then serves that data through an API, a dashboard, and a read-only MCP server for AI assistants.",
    "The pipeline runs weekly, validates the data before loading it, prevents duplicate records on re-runs, and fails the workflow when rows are rejected.",
    "I then added dbt models on top of the warehouse and a second warehouse on Google BigQuery. On BigQuery I tested idempotent loads, recovery from a bad load, per-job cost caps and least-privilege access, and five dbt objects matched the Postgres copy row for row (section 13).",
];
```

Add to the end of `demonstrates`:

```ts
    "**Cloud warehouses:** a second warehouse on BigQuery with an idempotent load, tested recovery from a bad load, per-job cost caps and least-privilege service accounts (section 13)",
```

Add to the end of `results`:

```ts
    { label: "Second warehouse", outcome: "BigQuery loaded by hand, with **five** dbt objects reconciled row for row against a local Postgres" },
```

Note: `page.tsx` lays the results out in a 5-column grid, so 11 tiles leave a short last row. That is cosmetic. If it bothers you, drop the "Time cleanup" tile or leave it.

---

## 2. The diagram (section 2, "The solution")

Copy `docs/images/pipeline-flow-v2.svg` from the pipeline repo to `public/images/data-pipeline/pipeline-flow.svg`, replacing the old file. Then update the image block's size and alt text:

```ts
{
    type: "img",
    src: "/images/data-pipeline/pipeline-flow.svg",
    alt: "Pipeline flow: Contentful Content Delivery API, extract.py, data/raw, transform.py, data/clean, load.py, PostgreSQL star schema hosted on Supabase, FastAPI with a read-only DB user, then the Next.js dashboard and a read-only MCP server as a second consumer of the API. From PostgreSQL, dbt builds analytics marts on Supabase. A separate manual path, not part of the weekly run, loads the same clean file with bq_load.py into a BigQuery star schema, where dbt builds the same models.",
    width: 1000,
    height: 850,
},
```

If you keep the old file name for a while, change `src` to match whatever you name the new file.

---

## 3. Section edits

### Section 3, Architecture (`id: "architecture"`)

Add two entries to the `dl` items, after `["Containerization", "Docker"]`:

```ts
["Transformation", "dbt (five models and 37 data tests)"],
["Second warehouse", "BigQuery, loaded by hand"],
```

Optional, only if you also want the snapshot line that exists in `case-study.md` and not on the page yet:

```ts
["Snapshot storage (optional)", "S3-compatible bucket (RustFS in Docker locally; GCP is the cloud target)"],
```

Add this paragraph block right after the `dl` block and before the paragraph that begins "The warehouse is a star schema":

```ts
{ type: "p", text: "**dbt marts.** Five dbt models (one staging view and four marts, two of them tables and two views) build on the star schema in a separate `analytics` schema, with 37 data tests. They run in CI against a throwaway Postgres and weekly in production against Supabase after a green load. The same models also run on BigQuery through portable macros, so one set of SQL serves both warehouses (section 13)." },
```

### Section 5, Reliability (`id: "reliability"`)

Add after the "Protecting against bad extracts" paragraph (the one that starts "Removed events are flagged as inactive"):

```ts
{ type: "p", text: "That guard counts rows, not content. A load with wrong names passes it. That is why I tested recovery separately, from a snapshot and from time travel, on the BigQuery copy (section 13)." },
```

### Section 6, Automation (`id: "automation"`)

The live page has no dbt paragraph, although `case-study.md` already did. Add both blocks right after the numbered list in "Pipeline workflow" and before the "**Pull-request code should never have access to real credentials.**" paragraph:

```ts
{ type: "p", text: "After a fully green load, a separate `dbt` job builds and tests the dbt marts in an `analytics` schema on Supabase. It connects as a role that can read the star schema and write only to `analytics`, so dbt cannot change the loaded data. A dbt failure turns only that job red and is listed in the run summary; the load has already finished. The AI-events mart is a view, so its \"has upcoming events\" flag is computed when it is queried and cannot go stale between runs. The API and dashboard still read the API's own SQL." },
{ type: "p", text: "The BigQuery load and its snapshots are not part of this workflow. They are manual for now." },
```

### Section 8, Engineering decisions (`id: "decisions"`)

Add at the end of the `blocks` array, after the "Separate trusted and untrusted execution" paragraph:

```ts
{ type: "h3", text: "No key files for the second warehouse" },
{ type: "p", text: "Each BigQuery job has its own service account with the smallest roles that work, reached by impersonation, so no key file exists to leak. A test fails if a key file is committed." },
{ type: "h3", text: "Caps per job, plus an alert" },
{ type: "p", text: "A cost cap refuses a too-large query before it runs. A budget alert only emails me. I use both, because neither does the other's job." },
{ type: "h3", text: "Authorize the dataset, not each view" },
{ type: "p", text: "One entry lets every view in the `analytics` dataset read the raw tables for a reader who cannot read those tables directly." },
```

### Section 9, How I worked with AI (`id: "ai"`)

Add to the end of the `items` array in the `ul`:

```ts
"For the BigQuery work, I used three phases per step: diagnose (read only), propose (describe the exact change), then implement and verify, with my approval between phases. I ran every cloud command myself, and the assistant never created or changed anything in Google Cloud.",
```

### Section 10, What I learned (`id: "learned"`)

Insert before `{ type: "h3", text: "What I'd do differently" }`:

```ts
{ type: "h3", text: "Guards, backups and recovery are three layers" },
{ type: "p", text: "A guard that counts rows missed bad content. I only learned that by loading bad data on purpose, then restoring the original." },
{ type: "h3", text: "A cost cap is not a budget" },
{ type: "p", text: "A cap protects one job. An alert warns about the month. Neither does the other's job." },
```

### Section 11, Limitations and next steps (`id: "limitations"`)

Add to the end of the limitations `ul` items:

```ts
"BigQuery is loaded by hand and is not part of the weekly run.",
"The BigQuery marts were reconciled against a local Postgres, not Supabase's live marts.",
```

Add to the end of the "Next" `ol` items:

```ts
"Add a read-only BigQuery account for the dashboard, using the authorized dataset.",
"Automate the BigQuery load and snapshots, which needs keyless authentication from GitHub Actions.",
```

---

## 4. New section 13

Add as a new entry in the `sections` array, after the `databricks` entry. The link to the comparison doc points at the GitHub `main` branch, so it will only work once `docs/warehouse-comparison.md` is merged there.

```ts
{
    id: "bigquery",
    title: "13. Second warehouse on BigQuery: reconciliation note",
    blocks: [
        { type: "callout", text: "**Status: loaded and tested in BigQuery in December 2026.** The load is idempotent, a deliberately bad load was recovered exactly, and five dbt objects matched a local Postgres row for row. The comparison used a local Postgres loaded from the same file, not Supabase's live marts, so it shows that the SQL translates faithfully, not that the live data agrees. BigQuery is loaded by hand and is not part of the weekly automated run." },
        { type: "p", text: "Supabase's Postgres stays the source of truth. The BigQuery layer loads a clean snapshot (`events_clean_2026-12-12.json`, 477 events) into the same star schema, using a load script that follows the same safety rules as `load.py`: validation, a half-size guard, soft deletes, and a catch-all group. The same dbt models then build on top. The snapshot is later than the one Databricks used (2026-11-28, 469 events), so the three warehouses hold different data and this section compares behavior, not row counts across them." },
        { type: "h3", text: "Re-run check (two loads)" },
        { type: "table", head: ["Run", "File", "Inserted / updated", "Rows / distinct / active after"], rows: [
            ["1", "`events_clean_2026-12-12.json`", "477 / 0", "477 / 477 / 477"],
            ["2", "the same file again", "0 / 477", "477 / 477 / 477"],
        ] },
        { type: "p", text: "The second run inserted nothing, and the row counts did not change. It reports 477 updated because, like `load.py`, the load rewrites every matched row. The dimension tables held 30 groups, 3 event types and 7 categories after both runs." },
        { type: "h3", text: "Mart comparison against a local Postgres" },
        { type: "p", text: "The same file was loaded into a throwaway local Postgres, `dbt build --target ci` ran there (42 of 42 passed), and each object's rows were compared with the BigQuery export, value for value." },
        { type: "table", head: ["Object", "Kind", "Rows", "Match?"], rows: [
            ["`stg_events`", "view", "477", "Yes"],
            ["`mart_events_per_month`", "table", "18", "Yes"],
            ["`mart_category_type_distribution`", "table", "21", "Yes"],
            ["`mart_ai_events_per_month`", "view", "18", "Yes"],
            ["`mart_trending_groups`", "view", "23", "Yes, and the order matched too"],
        ] },
        { type: "p", text: "A first comparison showed 14 name mismatches in `stg_events`. They were not data errors. PowerShell 5.1 read the exporter's output in a different code page and turned characters like the long dash into other letters. After a UTF-8 re-export, all five objects matched." },
        { type: "h3", text: "Recovery from a bad load" },
        { type: "p", text: "On a scratch copy of the data, I loaded the first 300 events with their names changed on purpose. The half-size guard passed, because it counts rows and not content. The load updated 300 rows and flagged 177 inactive. I then restored the table two ways: from a table snapshot, and from a time-travel copy. Both returned a table with the same checksum as before the bad load, with primary key and defaults intact." },
        { type: "h3", text: "Cost controls" },
        { type: "table", head: ["Control", "Setting", "Evidence"], rows: [
            ["Loader cap, per job", "512 MiB default", "The biggest load script billed 130 MiB. With a 50 MiB cap on the scratch dataset, the load was refused and the table was unchanged"],
            ["dbt cap, per job", "128 MiB default", "The biggest dbt query billed 40 MiB. With a 10 MiB cap, 6 of 42 steps failed and the rest passed or were skipped. A normal rebuild passed 42 of 42"],
            ["Budget alert", "$5 on this project, with a forecast rule", "An alert emails me. It does not stop spending"],
        ] },
        { type: "p", text: "BigQuery bills at least 10 MiB for each distinct table a query reads, and a script's cap is one shared budget. A week of testing billed about 5 GiB, roughly 0.5% of the monthly free allowance. A cap protects one job, not the month." },
        { type: "h3", text: "Access to views" },
        { type: "p", text: "A reader with access to the `analytics` dataset only could query the stored tables but got \"Access Denied\" on every view, including a view built on another view, because the views read the raw `star` tables. Authorizing the whole `analytics` dataset on `star` fixed it with one entry. The reader still could not query `star` directly, and the fix survived a full dbt rebuild." },
        { type: "h3", text: "What matched, what differed, and why" },
        { type: "ul", items: [
            "**Matched:** the re-run check, five dbt objects, and the recovery results.",
            "**Differed:** the BigQuery sandbox blocks the `MERGE` the loader needs, so billing had to be turned on. Each BigQuery job also took about 1.7 seconds, which I did not measure on the other warehouses.",
            "**Not compared:** Supabase's live marts, which have had weekly loads since 2026-12-12.",
        ] },
        { type: "h3", text: "What this does not show" },
        { type: "p", text: "BigQuery is a manual, one-off layer for now. It is not part of the Friday run, and automating it would need keyless authentication from GitHub Actions. I did not test whether replacing a table resets its time-travel history, accented letters next to an AI keyword, whether the authorization survives dropping and recreating `analytics`, a project-wide daily quota, or who receives the budget alert emails. There is no Databricks cost or speed measurement either. The full side-by-side is in [warehouse-comparison.md](https://github.com/jcsmileyjr/memphis-tech-events-pipeline/blob/main/docs/warehouse-comparison.md)." },
    ],
},
```

---

## 5. Appendix, "Problems I hit"

Add to the end of the `blocks` array of the `problems` appendix section, after the "Supabase connection details" paragraph:

```ts
{ type: "h3", text: "`MERGE` blocked in the BigQuery free sandbox" },
{ type: "p", text: "The loader's upsert is DML, which the sandbox does not allow, so I turned on billing." },
{ type: "h3", text: "A BigQuery snapshot needs one more permission" },
{ type: "p", text: "Setting an expiry needs `deleteSnapshot`, which the `dataEditor` role lacks. The owner takes the snapshot, and the loader restores it." },
{ type: "h3", text: "PowerShell garbled non-ASCII characters in exports" },
{ type: "p", text: "The data was fine. Setting UTF-8 and writing files with `Out-File -Encoding utf8` fixed it." },
```

---

## 6. Check before publishing

- Run `npm run build` (or your usual type check) in the website repo. The new entries use only existing block types, so it should compile as is.
- Open `/data-pipeline` and look at: the subtitle, the intro, the new results tile, the new diagram (tall on phones, so check the horizontal scroll), section 13's tables on a narrow screen, and the link at the end of section 13.
- The page title still says 469 events and the "as of" note still describes the Supabase snapshot. Both are intentional, and section 13 says BigQuery holds a later one (477).
- The `main` link only works after the pipeline repo's branch with `warehouse-comparison.md` is merged.
