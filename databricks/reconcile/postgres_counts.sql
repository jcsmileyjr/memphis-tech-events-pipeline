-- postgres_counts.sql -- READ-ONLY count checks for the Delta reconciliation.
--
-- Run this yourself in the Supabase SQL editor (or any Postgres client) against the warehouse.
-- It contains only SELECTs. Nothing here connects anywhere by itself, and no credentials are stored in the repo.
--
-- The output has the same shape as the count-check query in databricks/notebooks/03_gold_queries.sql
-- (metric, key, n), so the two result sets can be compared line by line.
-- The last two rows record WHEN Postgres was last loaded: copy them next to the snapshot filename + sha256.

SELECT metric, key, n FROM (
    SELECT 'events_total_all' AS metric, '' AS key, count(*)::bigint AS n FROM fact_events
    UNION ALL SELECT 'events_active',   '', count(*)::bigint FROM fact_events WHERE is_active
    UNION ALL SELECT 'events_inactive', '', count(*)::bigint FROM fact_events WHERE NOT is_active
    UNION ALL SELECT 'active_per_type', t.event_type_name, count(*)::bigint
              FROM fact_events f JOIN dim_event_type t ON t.event_type_id = f.event_type_id
              WHERE f.is_active GROUP BY t.event_type_name
    UNION ALL SELECT 'active_per_category', c.event_category_name, count(*)::bigint
              FROM fact_events f JOIN dim_event_category c ON c.event_category_id = f.event_category_id
              WHERE f.is_active GROUP BY c.event_category_name
    UNION ALL SELECT 'active_real_group', '', count(*)::bigint
              FROM fact_events f JOIN dim_group g ON g.group_id = f.group_id
              WHERE f.is_active AND NOT g.is_catch_all
    UNION ALL SELECT 'active_catch_all', '', count(*)::bigint
              FROM fact_events f JOIN dim_group g ON g.group_id = f.group_id
              WHERE f.is_active AND g.is_catch_all
    UNION ALL SELECT 'dim_event_type_rows', '', count(*)::bigint FROM dim_event_type
    UNION ALL SELECT 'dim_event_category_rows', '', count(*)::bigint FROM dim_event_category
    UNION ALL SELECT 'dim_group_rows', '', count(*)::bigint FROM dim_group
    UNION ALL SELECT 'dim_date_rows', '', count(*)::bigint FROM dim_date
    UNION ALL SELECT 'min_event_date', min(event_date)::text, NULL::bigint FROM fact_events
    UNION ALL SELECT 'max_event_date', max(event_date)::text, NULL::bigint FROM fact_events
    -- Postgres load time (UTC): the most recent loaded_at, and the most recent among still-active rows.
    UNION ALL SELECT 'postgres_max_loaded_at_utc',
                     to_char(max(loaded_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), NULL::bigint
              FROM fact_events
    UNION ALL SELECT 'postgres_min_loaded_at_utc_active',
                     to_char(min(loaded_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), NULL::bigint
              FROM fact_events WHERE is_active
) AS counts
ORDER BY metric, key;
