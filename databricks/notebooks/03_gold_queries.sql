-- Databricks notebook source
-- MAGIC %md
-- MAGIC # 03 Gold: the dashboard questions and the count checks (Delta SQL)
-- MAGIC
-- MAGIC Ported from `api/db.py` (the same questions the Next.js dashboard asks). Run **after** notebook 02.
-- MAGIC
-- MAGIC * Like the Postgres API, the dashboard queries do **not** filter on `is_active`. The count checks report active and inactive events separately.
-- MAGIC * The "top groups" query depends on today's date (Memphis time). Replace `today_chicago` with a `DATE'YYYY-MM-DD'` literal to pin it.
-- MAGIC
-- MAGIC Status: **unverified until run in Databricks.**

-- COMMAND ----------

-- PARAMETERS: edit these two lines only (the same catalog and schema as NAMESPACE in notebooks 01 and 02).
USE CATALOG <your_catalog>;
USE SCHEMA <your_schema>;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Total events ("How many events are in the warehouse?")

-- COMMAND ----------

SELECT count(*) AS total FROM fact_events;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Q1: How many events happen per month? (every month first to last event month, zeros included)

-- COMMAND ----------

WITH bounds AS (
    SELECT trunc(min(event_date), 'MM') AS first_month,
           trunc(max(event_date), 'MM') AS last_month
    FROM fact_events
),
months AS (
    SELECT explode(sequence(first_month, last_month, interval 1 month)) AS month_start
    FROM bounds
)
SELECT date_format(m.month_start, 'yyyy-MM') AS month,
       count(f.event_id)                      AS event_count
FROM months m
LEFT JOIN fact_events f
       ON f.event_date >= m.month_start
      AND f.event_date <  add_months(m.month_start, 1)
GROUP BY m.month_start
ORDER BY m.month_start;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Q2: Which event categories dominate? (all time)

-- COMMAND ----------

SELECT c.event_category_name AS event_category,
       count(f.event_id)     AS event_count
FROM dim_event_category c
LEFT JOIN fact_events f ON f.event_category_id = c.event_category_id
GROUP BY c.event_category_id, c.event_category_name
ORDER BY event_count DESC, c.event_category_name;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Q3: Which groups are most active? (catch-all excluded; 730-day window like the dashboard; top 10)
-- MAGIC Coverage first, then the ranking.

-- COMMAND ----------

WITH p AS (
    SELECT CAST(from_utc_timestamp(current_timestamp(), 'America/Chicago') AS DATE) AS today_chicago,
           730 AS days
)
SELECT count(*)                                        AS events_in_window,
       count(*) FILTER (WHERE NOT g.is_catch_all)      AS events_with_group
FROM fact_events f
JOIN dim_group g ON g.group_id = f.group_id
CROSS JOIN p
WHERE f.event_date >= date_sub(p.today_chicago, p.days);

-- COMMAND ----------

WITH p AS (
    SELECT CAST(from_utc_timestamp(current_timestamp(), 'America/Chicago') AS DATE) AS today_chicago,
           730 AS days
)
SELECT g.group_name, count(*) AS event_count
FROM fact_events f
JOIN dim_group g ON g.group_id = f.group_id
CROSS JOIN p
WHERE f.event_date >= date_sub(p.today_chicago, p.days)
  AND NOT g.is_catch_all
GROUP BY g.group_id, g.group_name
ORDER BY event_count DESC, g.group_name
LIMIT 10;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Q4: What time of day do events usually happen? (NULL times and the 23:59 placeholder excluded)
-- MAGIC Totals first, then the hours (gaps between the first and last hour filled with zero).

-- COMMAND ----------

SELECT count(*)                                              AS events_total,
       count(*) FILTER (WHERE event_time IS NULL)            AS excluded_no_time,
       count(*) FILTER (WHERE event_time = '23:59')          AS excluded_placeholder,
       count(*) - count(*) FILTER (WHERE event_time IS NULL)
                - count(*) FILTER (WHERE event_time = '23:59') AS events_with_time
FROM fact_events;

-- COMMAND ----------

WITH usable AS (
    SELECT CAST(substr(event_time, 1, 2) AS INT) AS hour
    FROM fact_events
    WHERE event_time IS NOT NULL AND event_time <> '23:59'
),
bounds AS (SELECT min(hour) AS first_hour, max(hour) AS last_hour FROM usable),
hours AS (SELECT explode(sequence(first_hour, last_hour)) AS hour FROM bounds)
SELECT h.hour, count(u.hour) AS event_count
FROM hours h
LEFT JOIN usable u ON u.hour = h.hour
GROUP BY h.hour
ORDER BY h.hour;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Count checks for the reconciliation
-- MAGIC One result set, shaped `metric, key, n`. `databricks/reconcile/postgres_counts.sql` returns the same shape, so the two outputs can be compared line by line.
-- MAGIC Per-type, per-category and real-group counts are over **active** events; inactive events are reported on their own line.

-- COMMAND ----------

SELECT metric, key, n FROM (
    SELECT 'events_total_all' AS metric, '' AS key, count(*) AS n FROM fact_events
    UNION ALL SELECT 'events_active',   '', count(*) FROM fact_events WHERE is_active
    UNION ALL SELECT 'events_inactive', '', count(*) FROM fact_events WHERE NOT is_active
    UNION ALL SELECT 'active_per_type', t.event_type_name, count(*)
              FROM fact_events f JOIN dim_event_type t ON t.event_type_id = f.event_type_id
              WHERE f.is_active GROUP BY t.event_type_name
    UNION ALL SELECT 'active_per_category', c.event_category_name, count(*)
              FROM fact_events f JOIN dim_event_category c ON c.event_category_id = f.event_category_id
              WHERE f.is_active GROUP BY c.event_category_name
    UNION ALL SELECT 'active_real_group', '', count(*)
              FROM fact_events f JOIN dim_group g ON g.group_id = f.group_id
              WHERE f.is_active AND NOT g.is_catch_all
    UNION ALL SELECT 'active_catch_all', '', count(*)
              FROM fact_events f JOIN dim_group g ON g.group_id = f.group_id
              WHERE f.is_active AND g.is_catch_all
    UNION ALL SELECT 'dim_event_type_rows', '', count(*) FROM dim_event_type
    UNION ALL SELECT 'dim_event_category_rows', '', count(*) FROM dim_event_category
    UNION ALL SELECT 'dim_group_rows', '', count(*) FROM dim_group
    UNION ALL SELECT 'dim_date_rows', '', count(*) FROM dim_date
    UNION ALL SELECT 'min_event_date', CAST(min(event_date) AS STRING), CAST(NULL AS BIGINT) FROM fact_events
    UNION ALL SELECT 'max_event_date', CAST(max(event_date) AS STRING), CAST(NULL AS BIGINT) FROM fact_events
)
ORDER BY metric, key;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## Silver run log (the re-run check: copy the rows for each of the three runs)

-- COMMAND ----------

SELECT run_at, snapshot_id, source_rows, rejected_rows,
       expected_inserted, expected_updated, expected_deactivated,
       fact_rows_after, fact_active_after, merge_operation_metrics
FROM silver_run_log
ORDER BY run_at;
