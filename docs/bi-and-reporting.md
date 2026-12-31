# BI charts and the weekly summary (Ticket B4)

A BI (business intelligence) tool turns warehouse tables into charts and dashboards. This project uses
Metabase on this computer, reading BigQuery. The existing Next.js dashboard is unchanged.

## Why Metabase and not Lightdash

| | Metabase | Lightdash |
|---|---|---|
| How it reads the data | Points at the warehouse tables | Built around a dbt project; metrics are [declared in dbt YAML](https://github.com/lightdash/lightdash) |
| What it takes to run here | Two containers: Metabase and its own Postgres | Also needs [S3-compatible object storage](https://docs.lightdash.com/self-host/production-deployment-checklist) to start |
| Changes to the dbt project | None | Metric definitions added to the model files |

The job is three charts over finished marts, so the simpler tool wins: no changes to existing dbt models and
less to run on a laptop with little spare memory. Lightdash would be worth another look if metrics had to be
defined once and explored many ways. Lightdash was compared from its documentation only; it was not installed.

## Which SQL is canonical

"Canonical" means the official version when two disagree.

| Used by | Canonical SQL |
|---|---|
| Metabase and the weekly summary | The dbt models in `dbt/models/marts` |
| The API and the Next.js dashboard | `api/db.py`, unchanged |

So the dbt models are **not** the one official definition for the whole project. What keeps the two the same:

- `tests/test_dbt_parity.py` (run in CI) checks the AI keyword list, and that four marts return the API's figures.
- `scripts/reconcile_bi.py` compares the BigQuery marts with what the dashboard shows, by hand.

Metabase selects and displays. The one calculation it does is adding up monthly counts for "Total events".
The weekly summary counts rows of `mart_event_listing` by category, type and group. The AI flag comes from
dbt. `mart_event_listing` is not covered by the parity test (the API has no matching query); the DAG's
reconcile step compares it between the local Postgres and BigQuery.

## Metabase: set up, start, stop, remove

Run from the project folder. It is on http://127.0.0.1:3001, this computer only. Public sharing is off.
**Do not run it at the same time as Airflow:** Docker does not have the memory for both.

First time only:

```powershell
.\.venv\Scripts\python.exe bi/setup_env.py
```

Start:

```powershell
docker compose --env-file .env.metabase -f bi/compose.yml up -d
```

Stop (charts and login are kept):

```powershell
docker compose --env-file .env.metabase -f bi/compose.yml down
```

Remove Metabase and **erase every chart, your login and the saved connection**:

```powershell
docker compose --env-file .env.metabase -f bi/compose.yml down -v
```

Then delete `.env.metabase`, and in Google Cloud delete the `mtsn-metabase` service account (and with it
its keys) and remove `analytics_kafka` from the authorized datasets of `star_kafka`.

Keep `.env.metabase` while Metabase exists: without its encryption key the saved connection cannot be read.

### The read-only connection

- Service account `mtsn-metabase`: BigQuery Job User on the project, BigQuery Data Viewer on `analytics_kafka`.
  Nothing on `star_kafka`; `analytics_kafka` is an authorized dataset there so its views work.
- It uses a key file, uploaded in Metabase and then deleted from disk. Never save it in this folder.
- In the connection form, fill **Project ID** and **Billing project ID** as well as the dataset. With them
  blank it did not save ("cannot find any matching datasets").
- Checked 2026-12-31: reading `mart_ai_events_per_month` worked; `CREATE TABLE` and reading
  `star_kafka.fact_events` were both refused.

### Charts

Dashboard "Memphis Tech Events", with auto-refresh off:

| Card | Mart |
|---|---|
| AI events per month (with all events and AI share) | `mart_ai_events_per_month` |
| Events per month | `mart_events_per_month` |
| Events by category and type | `mart_category_type_distribution` |
| Total events | `mart_events_per_month`, summed |

## Cost controls

| Control | Blocks or warns |
|---|---|
| BigQuery "Query usage per day" quota, 10 GiB for the project | Blocks new queries until midnight Pacific |
| $5 budget alert | Warns only |
| Metabase Adaptive cache, field scanning "never", no auto-refresh | Only reduces use |
| Stopping Metabase when not in use | Stops its queries |

The quota and the Metabase settings are set by hand in their web pages; no code here checks them. The quota
and the Adaptive cache policy were confirmed as set on 2026-12-31. The views
(`mart_ai_events_per_month`, `mart_trending_groups`) run their query again whenever no cached answer is used.

## Reconciliation results

Real run on 2026-12-31, snapshot `clean/2026-12-31`, allowed difference zero: **all 19 numbers matched**
(486 total events, and AI events for each of 18 months). Both sides held identical events.
Full output: [evidence/reconciliation-2026-12-31.md](evidence/reconciliation-2026-12-31.md).

To repeat it, both sides must be loaded from the same snapshot:

1. Run the DAG (see [runbook.md](runbook.md)).
2. `python scripts/reconcile_bi.py prepare --key <date>` (add `--replace` if `memphis_recon` exists).
3. `python scripts/reconcile_bi.py serve`, and leave it running.
4. In another terminal: `python scripts/reconcile_bi.py compare --key <date>`.

A mismatch exits with an error and names what differs. Publish nothing until the cause is known.

## The weekly summary

`weekly_report` runs in the DAG after reconcile, on Mondays at 10:00 AM Memphis time. How to run, pause and
troubleshoot it, and the 9:00 reminder, are in [runbook.md](runbook.md).

## Limits

- Everything runs on one laptop. A scheduled run happens only if it is on and Airflow is started.
- The Kafka path never marks removed events inactive, so a removed event can linger in `star_kafka`.
- Numbers are event counts only. There is no attendance or engagement data.
