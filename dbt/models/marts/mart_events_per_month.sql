-- Mirrors GET /stats/events-per-month: every month first..last event month, zeros included.
with bounds as (
    select date_trunc('month', min(event_date))::date as first_month,
           date_trunc('month', max(event_date))::date as last_month
    from {{ ref('stg_events') }}
),
months as (
    select generate_series(first_month, last_month, interval '1 month')::date as month_start
    from bounds
)
select
    to_char(m.month_start, 'YYYY-MM') as month,
    count(e.event_id)::int            as event_count
from months m
left join {{ ref('stg_events') }} e
       on e.event_date >= m.month_start
      and e.event_date <  m.month_start + interval '1 month'
group by m.month_start
order by m.month_start
