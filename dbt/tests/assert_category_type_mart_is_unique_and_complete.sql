-- Each (category, type) pair appears once, and the mart accounts for every event.
select 'duplicate pair' as problem, event_category, event_type
from {{ ref('mart_category_type_distribution') }}
group by event_category, event_type
having count(*) > 1
union all
select 'total mismatch', null, null
from (select 1 as one) as single_row   -- BigQuery has no SELECT ... WHERE without a FROM
where (select coalesce(sum(event_count), 0) from {{ ref('mart_category_type_distribution') }})
   <> (select count(*) from {{ source('star', 'fact_events') }})
