-- The rejected-row rule, seen from the warehouse side.
--
-- load.py (build_event) rejects a row when a required field is blank, event_type or
-- event_category is not one of the allowed values, or the date does not parse; rejected
-- rows are counted in load.log and fail the run (scripts/run_summary.py gate). They never
-- reach Postgres, so dbt cannot count them. What dbt CAN prove is that nothing load.py
-- would have rejected is sitting in fact_events (a bypassed loader, a manual insert, a
-- loosened constraint). This test returns every such row; it passes when there are none.
select
    f.event_id,
    case
        when coalesce(trim(f.event_id), '') = ''            then 'blank event_id'
        when coalesce(trim(f.name), '') = ''                then 'blank name'
        when f.event_date is null                           then 'missing event_date'
        when f.created_at is null or f.updated_at is null   then 'missing timestamp'
        when t.event_type_name is null
          or t.event_type_name not in ('In-Person', 'Virtual', 'Hybrid') then 'invalid event_type'
        when c.event_category_name is null
          or c.event_category_name not in
             ('Networking', 'Tech Talk', 'Workshop', 'Entrepreneur', 'Conference', 'Hackathon', 'AI')
                                                            then 'invalid event_category'
        when f.date_key <> ({{ as_int('extract(year from f.event_date)') }} * 10000
                          + {{ as_int('extract(month from f.event_date)') }} * 100
                          + {{ as_int('extract(day from f.event_date)') }}) then 'date_key does not match event_date'
    end as reason
from {{ source('star', 'fact_events') }} f
left join {{ source('star', 'dim_event_type') }}     t on t.event_type_id     = f.event_type_id
left join {{ source('star', 'dim_event_category') }} c on c.event_category_id = f.event_category_id
where coalesce(trim(f.event_id), '') = ''
   or coalesce(trim(f.name), '') = ''
   or f.event_date is null
   or f.created_at is null or f.updated_at is null
   or t.event_type_name is null
   or t.event_type_name not in ('In-Person', 'Virtual', 'Hybrid')
   or c.event_category_name is null
   or c.event_category_name not in
      ('Networking', 'Tech Talk', 'Workshop', 'Entrepreneur', 'Conference', 'Hackathon', 'AI')
   or f.date_key <> ({{ as_int('extract(year from f.event_date)') }} * 10000
                   + {{ as_int('extract(month from f.event_date)') }} * 100
                   + {{ as_int('extract(day from f.event_date)') }})
