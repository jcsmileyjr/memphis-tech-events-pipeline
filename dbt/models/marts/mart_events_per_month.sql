-- Mirrors GET /stats/events-per-month: every month first..last event month, zeros included.
-- Engine-specific syntax lives in macros/portable.sql so the same model builds on Supabase's Postgres and BigQuery.
with bounds as (
    select {{ month_start('min(event_date)') }} as first_month,
           {{ month_start('max(event_date)') }} as last_month
    from {{ ref('stg_events') }}
),
months as (
    {{ month_starts('bounds') }}
)
select
    {{ format_month('m.month_start') }} as month,
    {{ as_int('count(e.event_id)') }}            as event_count
from months m
left join {{ ref('stg_events') }} e
       on e.event_date >= m.month_start
      and e.event_date <  {{ add_month('m.month_start') }}
group by m.month_start
order by m.month_start
