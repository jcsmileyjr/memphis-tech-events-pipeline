-- load_events.sql (BigQuery) -- the transactional half of bq_load.py. Mirror of load.load().
--
-- bq_load.py has already validated the file and loaded two staging tables (in the default dataset):
--   load_stage_events  the VALID events only
--   load_stage_groups  every group from data/reference/groups.json
-- Query parameters:
--   @present_ids       ARRAY<STRING>  EVERY event_id in the file, rejected rows included, so a rejected
--                                     row is never mistaken for an event removed from the source
--   @min_fraction      FLOAT64        the half-size guard (0.5)
--   @event_types, @event_categories   ARRAY<STRING>  the allowed values, in seed order
--   @first_date, @last_date           DATE            range the events cover
--
-- Order and meaning are the same as load.py:
--   dimensions -> fact upsert -> half-size guard (counted AFTER the upsert) -> soft delete.
-- It all runs in ONE transaction, so a failed guard undoes the upsert too. Rows are never deleted.
-- The final SELECT is the result bq_load.py logs: inserted, updated, deactivated.

DECLARE staged INT64;
DECLARE existing INT64;
DECLARE merged INT64;
DECLARE active_after INT64;
DECLARE deactivated INT64;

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

-- Insert any missing type/category (DO NOTHING when present), numbered after the current maximum.
INSERT INTO dim_event_type (event_type_id, event_type_name)
SELECT (SELECT IFNULL(MAX(event_type_id), 0) FROM dim_event_type) + ROW_NUMBER() OVER (ORDER BY off), n
FROM UNNEST(@event_types) AS n WITH OFFSET off
WHERE n NOT IN (SELECT event_type_name FROM dim_event_type);

INSERT INTO dim_event_category (event_category_id, event_category_name)
SELECT (SELECT IFNULL(MAX(event_category_id), 0) FROM dim_event_category) + ROW_NUMBER() OVER (ORDER BY off), n
FROM UNNEST(@event_categories) AS n WITH OFFSET off
WHERE n NOT IN (SELECT event_category_name FROM dim_event_category);

-- Make sure dim_date covers every event date (no-op while inside the seeded range).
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

-- Fact upsert on event_id. Matched rows are always updated and set active again, like Postgres,
-- so an identical re-run reports 0 inserted and N updated.
SET staged = (SELECT COUNT(*) FROM load_stage_events);
SET existing = (SELECT COUNT(*) FROM load_stage_events S JOIN fact_events F ON F.event_id = S.event_id);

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

-- Every staged event must have been merged. A join that dropped one would make the counts lie.
IF merged != staged THEN
    ROLLBACK TRANSACTION;
    RAISE USING MESSAGE = FORMAT('Only %d of %d staged event(s) were merged; nothing was changed', merged, staged);
END IF;

-- Half-size guard (load.deactivate_missing): abort rather than deactivate everything after a
-- failed or partial extract. The count is taken after the upsert, exactly as load.py does.
SET active_after = (SELECT COUNT(*) FROM fact_events WHERE is_active);
IF active_after > 0 AND ARRAY_LENGTH(@present_ids) < active_after * @min_fraction THEN
    ROLLBACK TRANSACTION;
    RAISE USING MESSAGE = FORMAT(
        'Snapshot has %d event(s) but %d are active in the warehouse (less than %d%%); aborting so a partial extract cannot deactivate them',
        ARRAY_LENGTH(@present_ids), active_after, CAST(ROUND(@min_fraction * 100) AS INT64));
END IF;

-- Soft delete: flag events absent from this snapshot as inactive. Never deletes rows.
UPDATE fact_events SET is_active = FALSE
WHERE is_active AND event_id NOT IN UNNEST(@present_ids);
SET deactivated = @@row_count;

COMMIT TRANSACTION;

SELECT staged - existing AS inserted, existing AS updated, deactivated AS deactivated;
