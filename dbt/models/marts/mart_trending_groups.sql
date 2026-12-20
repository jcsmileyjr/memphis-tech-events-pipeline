-- Mirrors GET /trending/groups with its default window (var trending_window_days = 90).
-- A VIEW: "today" (Memphis time) is evaluated each time it is read, like the API.
-- The catch-all group is excluded. Same order as the API: count desc, then group name.
select
    group_name,
    {{ as_int('count(*)') }} as event_count
from {{ ref('stg_events') }}
where event_date >= {{ subtract_days(today_in(var('memphis_tz')), var('trending_window_days')) }}
  and not is_catch_all
group by group_id, group_name
order by event_count desc, group_name
