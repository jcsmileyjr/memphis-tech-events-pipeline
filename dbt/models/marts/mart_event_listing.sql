-- One row per event, public fields only, for the weekly report (Ticket B4).
-- No description or short intro: those can hold contact details.
-- is_ai uses the same definition as mart_ai_events_per_month (macros/portable.sql).
-- group_name is NULL for the catch-all group, which means "no named group".
--
-- Not built on Supabase: the Friday run must stay as it was.
{{ config(enabled = target.name != 'supabase') }}

select
    event_id,
    event_date,
    event_time,
    event_name,
    event_type,
    event_category,
    case when is_catch_all then null else group_name end as group_name,
    is_active,
    ({{ is_ai_event('event_category', 'event_name') }}) as is_ai
from {{ ref('stg_events') }}
