-- One row per event with its dimension names. Same joins as EVENT_SELECT in api/db.py.
-- Deliberately does NOT filter is_active, matching the API.
select
    f.event_id,
    f.name                  as event_name,
    f.event_date,
    f.event_time,
    f.is_active,
    t.event_type_name       as event_type,
    c.event_category_name   as event_category,
    g.group_id,
    g.group_name,
    g.is_catch_all
from {{ source('star', 'fact_events') }} f
join {{ source('star', 'dim_event_type') }}     t on t.event_type_id     = f.event_type_id
join {{ source('star', 'dim_event_category') }} c on c.event_category_id = f.event_category_id
join {{ source('star', 'dim_group') }}          g on g.group_id          = f.group_id
