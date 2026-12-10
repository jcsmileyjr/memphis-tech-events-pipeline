-- create_dbt_user.sql -- role the weekly dbt job connects as (dbt/, pipeline.yml "dbt" job).
-- NOT run by any script or workflow. Run it yourself in the Supabase SQL editor as the
-- postgres user, connected to the Memphis events database.
--
-- What the role can do:
--   * read the five star-schema tables in public (SELECT only);
--   * own the analytics schema, so it can create, replace and drop objects there.
-- What it cannot do: write to public, create objects in public, create schemas elsewhere,
-- or create roles or databases. It gets no database-level CREATE on purpose.
--
-- 1. Replace CHANGE_ME below with a strong password (do not commit it).
-- 2. Store the pooler credentials as the repository secrets DBT_SUPABASE_HOST,
--    DBT_SUPABASE_USER (dbt_runner.<project-ref>) and DBT_SUPABASE_PASSWORD.
--
-- Safe to re-run: the role is only created if missing; grants are idempotent.
-- If a star-schema table is ever dropped and recreated, run this script again: grants
-- are lost with the table. New public tables are NOT readable by default; add a GRANT
-- below (and a dbt source) when a model needs one.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dbt_runner') THEN
        CREATE ROLE dbt_runner LOGIN PASSWORD 'CHANGE_ME'
            NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

-- CONNECT on the database you are currently connected to.
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO dbt_runner', current_database());
END
$$;

-- Read-only access to the star schema (the tables dbt/models/sources.yml declares).
GRANT USAGE ON SCHEMA public TO dbt_runner;
GRANT SELECT ON fact_events, dim_event_type, dim_event_category, dim_group, dim_date TO dbt_runner;

-- The analytics schema belongs to dbt_runner. The current user must be a member of the
-- role to hand it ownership.
GRANT dbt_runner TO CURRENT_USER;
CREATE SCHEMA IF NOT EXISTS analytics;
ALTER SCHEMA analytics OWNER TO dbt_runner;
