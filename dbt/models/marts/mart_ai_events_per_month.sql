-- Mirrors GET /stats/ai-events-per-month. AI event = category is AI OR the NAME contains a
-- keyword as a whole word. The keyword list is var ai_keyword_pattern, which must stay equal
-- to AI_KEYWORD_PATTERN in api/db.py (the API is canonical; tests/test_dbt_parity.py checks).
-- It is a view (dbt_project.yml), so has_upcoming_events is evaluated at query time, like the API.
-- Engine-specific syntax (dates, regex, FILTER) lives in macros/portable.sql.
with bounds as (
    select {{ month_start('min(event_date)') }} as first_month,
           {{ month_start('max(event_date)') }} as last_month
    from {{ ref('stg_events') }}
),
months as (
    {{ month_starts('bounds') }}
),
counts as (
    select
        m.month_start,
        {{ as_int('count(e.event_id)') }} as event_count,
        {{ as_int(count_where('e.event_id', is_ai_event('e.event_category', 'e.event_name'))) }} as ai_count,
        {{ as_int(count_where('e.event_id', is_ai_keyword_only('e.event_category', 'e.event_name'))) }} as ai_keyword_only_count,
        coalesce({{ any_true('e.event_date >= ' ~ today_in(var('memphis_tz'))) }}, false) as has_upcoming_events
    from months m
    left join {{ ref('stg_events') }} e
           on e.event_date >= m.month_start
          and e.event_date <  {{ add_month('m.month_start') }}
    group by m.month_start
)
select
    {{ format_month('month_start') }} as month,
    event_count,
    ai_count,
    {{ share('ai_count', 'event_count') }} as ai_share,
    ai_keyword_only_count,
    has_upcoming_events
from counts
order by month_start
