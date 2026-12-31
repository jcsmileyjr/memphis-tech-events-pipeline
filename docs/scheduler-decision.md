# Decision: who schedules the weekly run

**Status:** decided, 2026-12-29 (Ticket B3).

## Current owner: GitHub Actions

`.github/workflows/pipeline.yml` runs every Friday night (Memphis time): tests, extract, transform,
load into Supabase, then a separate dbt job. It can also be started by hand.

## Comparison

| | GitHub Actions (now) | Local Airflow (Ticket B3) |
|---|---|---|
| Where it runs | GitHub's computers | This laptop, in Docker |
| Runs when the laptop is off | Yes | No |
| Schedule | Weekly | Mondays 10:00 AM, when the laptop is on (Ticket B4) |
| Keeping it running | Nothing to host | Four containers, plus Redpanda and a snapshot server |
| Secrets | GitHub repository secrets | A file on this laptop |
| Retries | Contentful requests only, inside `extract.py`; no job retries | Per step, only where safe to repeat |
| Seeing a failure | Run turns red on GitHub | Red task and a Discord message |
| Reload an old day | By hand: `load.py --snapshot` | A backfill run into a separate copy |
| Loads into | Supabase with `load.py` | Local Postgres and BigQuery through Kafka |

**Known weak point of Actions:** GitHub disables scheduled workflows after 60 days without repository activity.

## Decision

**Update (Ticket B4, 2026-12-31):** the local DAG now has its own Monday schedule, for the weekly report. It
writes only to local stores and BigQuery, never to Supabase, so there are still no two writers.

**GitHub Actions stays the only production scheduler.** Airflow is a learning path, and its dbt step is
a deliberate second copy, not the production run.

Why: the job is one short weekly chain. Airflow would add a machine that must stay on, more software to
update, and more secrets to look after, to solve problems this job does not have today. The claim made
for Airflow is only that it was orchestrated locally with a documented failure drill.

## What would have to change for Airflow to take over

1. **A reason:** for example many sources, steps that depend on each other across pipelines, or regular backfills.
2. **A host that is always on**, with its cost approved. This laptop does not qualify.
3. **The same loading rules.** The Kafka consumers never mark removed events inactive. Production needs
   `load.py` (soft deletes and the small-snapshot guard) and the rejected-row check.
4. **A Supabase target** for loading and dbt, approved on purpose. The task image has none today.
5. **Security:** replace the mounted Docker socket (it gives the scheduler control of the machine), use a
   secrets manager, proper logins, and HTTPS.
6. **Operations:** back up Airflow's database, plan upgrades, and add an alert for "the run never started".
7. **A switch-over plan:** run both against test targets and compare, then turn the Actions schedule off in
   the same change that turns Airflow's on, so there are never two writers.
