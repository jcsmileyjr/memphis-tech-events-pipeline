-- Mirrors GET /stats/ai-events-per-month. AI event = category is AI OR the NAME contains a
-- keyword as a whole word. The keyword list is var ai_keyword_pattern, which must stay equal
-- to AI_KEYWORD_PATTERN in api/db.py (the API is canonical; tests/test_dbt_parity.py checks).
-- It is a view (dbt_project.yml), so has_upcoming_events is evaluated at query time, like the API.
with bounds as (
    select date_trunc('month', min(event_date))::date as first_month,
           date_trunc('month', max(event_date))::date as last_month
    from {{ ref('stg_events') }}
),
months as (
    select generate_series(first_month, last_month, interval '1 month')::date as month_start
    from bounds
),
counts as (
    select
        m.month_start,
        count(e.event_id)::int as event_count,
        (count(e.event_id) filter (
            where e.event_category = '{{ var("ai_category") }}' or e.event_name ~* '{{ var("ai_keyword_pattern") }}'))::int as ai_count,
        (count(e.event_id) filter (
            where e.event_category <> '{{ var("ai_category") }}' and e.event_name ~* '{{ var("ai_keyword_pattern") }}'))::int as ai_keyword_only_count,
        coalesce(bool_or(e.event_date >= (now() at time zone '{{ var("memphis_tz") }}')::date), false) as has_upcoming_events
    from months m
    left join {{ ref('stg_events') }} e
           on e.event_date >= m.month_start
          and e.event_date <  m.month_start + interval '1 month'
    group by m.month_start
)
select
    to_char(month_start, 'YYYY-MM') as month,
    event_count,
    ai_count,
    round(ai_count::numeric / nullif(event_count, 0), 4)::float as ai_share,
    ai_keyword_only_count,
    has_upcoming_events
from counts
order by month_start
