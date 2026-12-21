-- create_tables.sql (BigQuery) -- star schema for the Memphis events warehouse.
-- Mirror of sql/create_tables.sql. Run by `python bq_load.py --init` with the dataset set as the
-- default dataset, so table names below are unqualified. Safe to re-run: every statement is idempotent.
--
-- What BigQuery does differently from Postgres:
--   * No identity columns: the dimension ids below are pinned, in the same order as the
--     Postgres seed (In-Person = 1, Virtual = 2, Hybrid = 3, and so on).
--   * Primary keys are metadata only (NOT ENFORCED). There are no foreign keys, CHECK
--     constraints or unique indexes. bq_load.py validates rows before loading, and the dbt
--     tests check the result.

CREATE TABLE IF NOT EXISTS dim_event_type (
    event_type_id    INT64 NOT NULL,
    event_type_name  STRING NOT NULL,
    PRIMARY KEY (event_type_id) NOT ENFORCED
);

CREATE TABLE IF NOT EXISTS dim_event_category (
    event_category_id    INT64 NOT NULL,
    event_category_name STRING NOT NULL,
    PRIMARY KEY (event_category_id) NOT ENFORCED
);

-- group_id is the source id from data/reference/groups.json. is_catch_all marks "Random Group" (id 29).
CREATE TABLE IF NOT EXISTS dim_group (
    group_id           INT64 NOT NULL,
    group_name         STRING NOT NULL,
    group_description  STRING,
    is_catch_all       BOOL NOT NULL,
    PRIMARY KEY (group_id) NOT ENFORCED
);

CREATE TABLE IF NOT EXISTS dim_date (
    date_key     INT64 NOT NULL,      -- YYYYMMDD
    full_date    DATE NOT NULL,
    year         INT64 NOT NULL,
    quarter      INT64 NOT NULL,
    month        INT64 NOT NULL,
    month_name   STRING NOT NULL,
    month_start  DATE NOT NULL,
    day_of_week  INT64 NOT NULL,      -- ISO: 1 = Monday
    day_name     STRING NOT NULL,
    is_weekend   BOOL NOT NULL,
    PRIMARY KEY (date_key) NOT ENFORCED
);

-- One row per event (grain). event_id is Contentful's sys.id.
CREATE TABLE IF NOT EXISTS fact_events (
    event_id           STRING NOT NULL,
    date_key           INT64 NOT NULL,
    event_date         DATE NOT NULL,
    event_time         TIME,           -- local America/Chicago wall clock; NULL if unknown
    event_type_id      INT64 NOT NULL,
    event_category_id  INT64 NOT NULL,
    group_id           INT64 NOT NULL,
    name               STRING NOT NULL,
    description        STRING,
    short_intro        STRING,
    created_at         TIMESTAMP NOT NULL,
    updated_at         TIMESTAMP NOT NULL,
    is_active          BOOL DEFAULT TRUE NOT NULL,                  -- BigQuery wants DEFAULT before NOT NULL
    loaded_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP() NOT NULL,
    PRIMARY KEY (event_id) NOT ENFORCED
);

-- Static dimension values (the standardized sets from transform.py), only the ones that are missing.
INSERT INTO dim_event_type (event_type_id, event_type_name)
SELECT id, name
FROM UNNEST([STRUCT(1 AS id, 'In-Person' AS name), STRUCT(2, 'Virtual'), STRUCT(3, 'Hybrid')])
WHERE name NOT IN (SELECT event_type_name FROM dim_event_type);

INSERT INTO dim_event_category (event_category_id, event_category_name)
SELECT id, name
FROM UNNEST([STRUCT(1 AS id, 'Networking' AS name), STRUCT(2, 'Tech Talk'), STRUCT(3, 'Workshop'),
             STRUCT(4, 'Entrepreneur'), STRUCT(5, 'Conference'), STRUCT(6, 'Hackathon'), STRUCT(7, 'AI')])
WHERE name NOT IN (SELECT event_category_name FROM dim_event_category);

-- dim_date seed: 2025-09-01 through 2035-12-31 (same range as Postgres). load_events.sql extends it.
-- BigQuery's DAYOFWEEK is 1 = Sunday; MOD(dow + 5, 7) + 1 turns it into ISO (1 = Monday ... 7 = Sunday).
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
FROM UNNEST(GENERATE_DATE_ARRAY(DATE '2025-09-01', DATE '2035-12-31')) AS d
WHERE CAST(FORMAT_DATE('%Y%m%d', d) AS INT64) NOT IN (SELECT date_key FROM dim_date);

-- dim_group is filled by bq_load.py from data/reference/groups.json (including
-- is_catch_all = TRUE for id 29), before fact_events is loaded.
