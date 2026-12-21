-- Mirrors GET /stats/events-per-category (the sum over event_type per category) and adds
-- the event-type split, which the API does not expose. Every category x type pair appears,
-- zeros included. Rows come from the dimensions so a category with no events still shows.
select
    c.event_category_name as event_category,
    t.event_type_name     as event_type,
    {{ as_int('count(e.event_id)') }} as event_count
from {{ source('star', 'dim_event_category') }} c
cross join {{ source('star', 'dim_event_type') }} t
left join {{ ref('stg_events') }} e
       on e.event_category = c.event_category_name
      and e.event_type     = t.event_type_name
group by c.event_category_name, t.event_type_name
order by c.event_category_name, t.event_type_name
