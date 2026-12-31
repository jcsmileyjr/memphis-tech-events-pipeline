# Runbook: local Airflow

This is the **learning path**. The real weekly run is GitHub Actions (`.github/workflows/pipeline.yml`),
and nothing here changes it. See [scheduler-decision.md](scheduler-decision.md).

Run every command in PowerShell **from the project folder**.

## What runs

```
choose_path -> extract -> transform -> bucket -> publish -> load (postgres, bigquery): consume -> wait_caught_up -> dbt
                                                         -> reconcile -> alert_on_rejects
                                                                   -> weekly_report
```

The two databases are the local Postgres (`memphis_kafka`) and BigQuery (`star_kafka`). Never Supabase.

## Before the first run

- Docker Desktop, the local Postgres service, `.env` and `.venv` are set up.
- BigQuery datasets, grants, and the two sign-in files `~/.mtsn-gcp/loader/adc.json` and `~/.mtsn-gcp/dbt/adc.json` exist.
- Create the settings file (it never changes lines you already have):

```powershell
.\.venv\Scripts\python.exe orchestration/setup_env.py
```

- For alerts, add `DISCORD_WEBHOOK_URL='...'` to `.env.airflow`. The address is a secret.
- Build the task images (again after any code change):

```powershell
docker build -t pipeline:runtime .
```

```powershell
docker build -f orchestration/Dockerfile.tasks -t mtsn-tasks:local .
```

## Start

In this order: Airflow needs the network that Redpanda creates.

```powershell
docker compose up -d
```

```powershell
docker compose -f kafka_transport/docker-compose.yml up -d
```

```powershell
docker compose --env-file .env.airflow -f orchestration/compose.yml up -d --build
```

The web page is http://127.0.0.1:8080, user `admin`. To show the password:

```powershell
docker exec mtsn-airflow-airflow-apiserver-1 cat /opt/airflow/auth/passwords.json
```

## Stop

```powershell
docker compose --env-file .env.airflow -f orchestration/compose.yml down
```

```powershell
docker compose -f kafka_transport/docker-compose.yml down
```

```powershell
docker compose down
```

Without `-v`, run history, Kafka messages and snapshots are kept.

## Run

Press **Trigger** on `memphis_events` in the web page, or:

```powershell
docker exec mtsn-airflow-airflow-scheduler-1 airflow dags trigger memphis_events
```

## Weekly schedule

The DAG runs **Mondays at 10:00 AM** Memphis time, only if this computer is on, Airflow is started and
the DAG is not paused. You can still trigger it by hand; a manual run does not count as a scheduled one.

- **Started late:** the newest missed Monday runs as soon as Airflow starts. Older missed weeks are skipped.
- **Very first run:** if Airflow was not running on the first Monday and is started more than about
  16 hours later, that week is skipped.
- **Stop the schedule:** `docker exec mtsn-airflow-airflow-scheduler-1 airflow dags pause memphis_events`

## The 9:00 AM reminder

Windows Task Scheduler runs `orchestration/reminder.py` on Mondays at 9:00. It posts to the alert channel
whether everything is ready or not, so **no message means the computer was off or asleep**. It only looks;
it starts nothing. Try it without sending:

```powershell
.\.venv\Scripts\python.exe orchestration/reminder.py --dry-run
```

Register it once, from the project folder. The times are this computer's clock (Central time).

```powershell
$root = (Get-Location).Path
$action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\pythonw.exe" -Argument "orchestration\reminder.py" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 9:00am
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Memphis events reminder" -Action $action -Trigger $trigger -Settings $settings
```

Send one now to test it, or remove it:

```powershell
Start-ScheduledTask -TaskName "Memphis events reminder"
```

```powershell
Unregister-ScheduledTask -TaskName "Memphis events reminder" -Confirm:$false
```

## The weekly report

`weekly_report` runs after `reconcile` succeeds and writes
`mtsn-reports/weekly-summary/<Monday>_to_<Sunday>.md` for the last full week. Running it again for the same
week replaces the file. It has its own bucket key (`REPORT_S3_*` in `.env.airflow`). It fails, and writes
nothing, if the report contains anything that looks like an email address: fix the event in Contentful.
Events removed from Contentful can linger in `star_kafka`, so read the list before publishing.

## Backfill

Loads one snapshot from the bucket into a **separate copy**: Postgres schema `backfill` and BigQuery
dataset `star_kafka_backfill`. The copy is emptied first. The live tables are not touched.

```powershell
docker exec mtsn-airflow-airflow-scheduler-1 airflow dags trigger memphis_events --conf '{\"snapshot\": \"2026-12-12\"}'
```

In the web page, type the date in the `snapshot` box. extract, transform, bucket and dbt show as skipped.
It does not build the summary (dbt) tables for the copy.

## When you get an alert

The message names the task, the run and the number of attempts, never the error.
Open that run in the web page, click the red task, and read its log.
After fixing the cause, trigger a new run.

| Problem | What to do |
|---|---|
| `extract` failed | Read the log. `401 Unauthorized` means the Contentful token is wrong: correct it in `.env.airflow`, run the Airflow "Start" command again, trigger |
| `load.consume` failed | The database named in the alert could not be written. Check it is running and its settings are right. Nothing was committed, so the next run picks the messages up |
| `alert_on_rejects` failed | Rows were rejected. The `load.consume` log says why (`rejected partition ... : reason`). Fix the event in Contentful and run again. The good rows are already loaded |
| `bucket` says the snapshot already exists with DIFFERENT data | The events changed since today's first run. The first snapshot is never replaced, so run again tomorrow. The Friday run is not affected |
| No alert arrived, but the run is red | The log says why (`Alert not sent` or `Alert attempt ... failed`). Check the webhook in `.env.airflow` |

## The failure drill

One command per failure. Test values only, and no settings file is edited: the script restarts Airflow
with one value overridden, then puts it back. **The alerts are real** and go to your webhook.

```powershell
.\.venv\Scripts\python.exe orchestration/drill.py bad-token
```

```powershell
.\.venv\Scripts\python.exe orchestration/drill.py rejected-row
```

```powershell
.\.venv\Scripts\python.exe orchestration/drill.py unreachable-db
```

To confirm recovery after each one:

```powershell
.\.venv\Scripts\python.exe orchestration/drill.py recover
```

### Results (real runs, 2026-12-29)

The alert text is copied from the task logs, which record what was accepted by the webhook.

#### 1. Bad token

- **Cause:** `CONTENTFUL_ACCESS_TOKEN` set to `drill-bad-token`.
- **Failed:** `extract`. Everything after it did not run.
- **Retried:** yes, 3 attempts in total.
- **Alert (one):**

```
Memphis events pipeline (local Airflow): FAILED
Task: extract
Run: drill_bad-token_20261229_170628
Attempts: 3
What to do: docs/runbook.md
```

- **Fix:** restore the real token (the script does).
- **Recovery:** run `drill_recover_20261229_170946` succeeded, 477 rows, 0 rejected, no alert.

#### 2. Rejected row

- **Cause:** a test snapshot `drill-rejected` (3 good rows, 1 with a group that does not exist), run as a backfill, so live tables are not touched.
- **Flagged by:** `alert_on_rejects`, after both databases loaded 3 rows and matched. The log reason: `group_id 999999 is not in groups.json`.
- **Retried:** no. The same bad row would be rejected again.
- **Alert (one):**

```
Memphis events pipeline (local Airflow): FAILED
Task: alert_on_rejects
Run: drill_rejected-row_20261229_171909
Attempts: 1
Rejected rows: bigquery 1, postgres 1
What to do: docs/runbook.md
```

- **Fix:** correct the data at its source. For the drill there is nothing to fix.
- **Recovery:** run `drill_recover_20261229_171430` succeeded, 0 rejected, no alert. (It ran before the fix below; the later recovery runs used the fixed code.)

**The first attempt at this drill found a bug** (run `drill_rejected-row_20261229_171241`). Both
`wait_caught_up` tasks failed, so two alerts named the wrong step. `publish` wrote its result and a log
line to two different output streams; Docker put the log line last, and Airflow passed that line on
instead of the result. It was a timing race that could hit any run, not something the bad row caused.
Both now go to one stream (`orchestration/steps.py`), with a test.

#### 3. Unreachable database

- **Cause:** `LOCAL_PG_PORT` set to `1`.
- **Failed:** `load.consume (postgres)`. BigQuery consume and dbt still succeeded. `reconcile` did not run.
- **Retried:** yes, 3 attempts in total (and each attempt tries the write 3 times).
- **Alert (one):**

```
Memphis events pipeline (local Airflow): FAILED
Task: load.consume (postgres)
Run: drill_unreachable-db_20261229_172110
Attempts: 3
What to do: docs/runbook.md
```

- **Fix:** restore the port (the script does).
- **Recovery:** run `drill_recover_20261229_172459` succeeded. Postgres read the 477 messages left waiting plus 477 new ones; rows are updated by `event_id`, and afterwards both databases held 477 rows with the same fingerprint.

## Turn it off or undo it

**Stop only:** the "Stop" commands above.

**Delete Airflow's local data** (run history, logs, its password, working files):

```powershell
docker compose --env-file .env.airflow -f orchestration/compose.yml down -v
```

```powershell
docker volume rm mtsn-airflow-raw mtsn-airflow-clean
```

```powershell
docker image rm mtsn-airflow:local mtsn-tasks:local
```

**Also created by this work.** Remove these only if you no longer want them:

- Local Postgres `memphis_kafka`: schemas `analytics` and `backfill`.
- BigQuery datasets `analytics_kafka` and `star_kafka_backfill`, and the `mtsn-dbt` viewer grant on `star_kafka`.
- `~/.mtsn-gcp/` (sign-in files) and `.env.airflow` (secrets).
- The Discord webhook (channel settings, Integrations).
- Kafka topics `events_airflow*` and the snapshot `clean/drill-rejected`. These are harmless to keep.

**Undo the code:** `git revert` the Ticket B3 commits, newest first. They are on `feat-airflow-v1`;
if the branch is never merged, deleting it is enough. `git log main..feat-airflow-v1` lists them.
The Friday workflow does not use any of this.
