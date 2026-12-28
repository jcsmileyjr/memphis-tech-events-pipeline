-- merge_events.sql (BigQuery) -- upsert ONE BATCH from Kafka into star_kafka.
-- sql/bigquery/load_events.sql is not reused: it assumes the whole file and would mark every
-- event missing from a batch as inactive.
-- Staging tables (loaded first): load_stage_events (no repeated event_id), load_stage_groups.
-- Parameters: @first_date, @last_date DATE -- the range this batch covers.

DECLARE staged INT64;
DECLARE merged INT64;

BEGIN TRANSACTION;

MERGE dim_group T
USING load_stage_groups S
ON T.group_id = S.group_id
WHEN MATCHED THEN UPDATE SET
    group_name = S.group_name,
    group_description = S.group_description,
    is_catch_all = S.is_catch_all
WHEN NOT MATCHED THEN INSERT (group_id, group_name, group_description, is_catch_all)
    VALUES (S.group_id, S.group_name, S.group_description, S.is_catch_all);

INSERT INTO dim_date (date_key, full_date, year, quarter, month, month_name, month_start,
                      day_of_week, day_name, is_weekend)
SELECT
    CAST(FORMAT_DATE('%Y%m%d', d) AS INT64),
    d,
    EXTRACT(YEAR FROM d),
    EXTRACT(QUARTER FROM d),
    EXTRACT(MONTH FROM d),
    FORMAT_DATE('%B', d),
    DATE_TRUNC(d, MONTH),
    MOD(EXTRACT(DAYOFWEEK FROM d) + 5, 7) + 1,
    FORMAT_DATE('%A', d),
    EXTRACT(DAYOFWEEK FROM d) IN (1, 7)
FROM UNNEST(GENERATE_DATE_ARRAY(@first_date, @last_date)) AS d
WHERE CAST(FORMAT_DATE('%Y%m%d', d) AS INT64) NOT IN (SELECT date_key FROM dim_date);

SET staged = (SELECT COUNT(*) FROM load_stage_events);

MERGE fact_events T
USING (
    SELECT S.*, ty.event_type_id, ca.event_category_id
    FROM load_stage_events S
    JOIN dim_event_type ty ON ty.event_type_name = S.event_type
    JOIN dim_event_category ca ON ca.event_category_name = S.event_category
) S
ON T.event_id = S.event_id
WHEN MATCHED THEN UPDATE SET
    date_key = S.date_key,
    event_date = S.event_date,
    event_time = S.event_time,
    event_type_id = S.event_type_id,
    event_category_id = S.event_category_id,
    group_id = S.group_id,
    name = S.name,
    description = S.description,
    short_intro = S.short_intro,
    created_at = S.created_at,
    updated_at = S.updated_at,
    is_active = TRUE,
    loaded_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT (event_id, date_key, event_date, event_time, event_type_id,
                              event_category_id, group_id, name, description, short_intro,
                              created_at, updated_at, is_active, loaded_at)
    VALUES (S.event_id, S.date_key, S.event_date, S.event_time, S.event_type_id,
            S.event_category_id, S.group_id, S.name, S.description, S.short_intro,
            S.created_at, S.updated_at, TRUE, CURRENT_TIMESTAMP());
SET merged = @@row_count;

IF merged != staged THEN
    ROLLBACK TRANSACTION;
    RAISE USING MESSAGE = FORMAT('Only %d of %d staged event(s) were merged; nothing was changed', merged, staged);
END IF;

COMMIT TRANSACTION;
