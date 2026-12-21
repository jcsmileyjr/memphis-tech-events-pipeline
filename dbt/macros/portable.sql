{#
  Portable SQL for the marts: one macro per construct whose syntax differs between engines.

  default__*   is the SQL the project always used (Supabase's Postgres and the throwaway CI Postgres).
               It must keep emitting exactly that SQL: the Friday dbt run and the CI parity tests depend on it.
  bigquery__*  is the BigQuery equivalent (Ticket B1).

  Models call the plain name, e.g. {{ month_start('min(event_date)') }}; dbt picks the version for the target.
  A test (tests/test_dbt_bigquery.py) fails if Postgres-only syntax creeps back into a model.
#}


{# ---- dates ---------------------------------------------------------------------------------- #}

{% macro month_start(x) %}{{ return(adapter.dispatch('month_start', 'memphis_events')(x)) }}{% endmacro %}
{% macro default__month_start(x) %}date_trunc('month', {{ x }})::date{% endmacro %}
{% macro bigquery__month_start(x) %}DATE_TRUNC({{ x }}, MONTH){% endmacro %}

{# A select that lists every month start from first_month to last_month, in a column month_start.
   `bounds` is the name of a CTE with columns first_month and last_month. #}
{% macro month_starts(bounds) %}{{ return(adapter.dispatch('month_starts', 'memphis_events')(bounds)) }}{% endmacro %}
{% macro default__month_starts(bounds) %}select generate_series(first_month, last_month, interval '1 month')::date as month_start
    from {{ bounds }}{% endmacro %}
{% macro bigquery__month_starts(bounds) %}select month_start
    from {{ bounds }}, unnest(generate_date_array(first_month, last_month, interval 1 month)) as month_start{% endmacro %}

{% macro add_month(x) %}{{ return(adapter.dispatch('add_month', 'memphis_events')(x)) }}{% endmacro %}
{% macro default__add_month(x) %}{{ x }} + interval '1 month'{% endmacro %}
{% macro bigquery__add_month(x) %}DATE_ADD({{ x }}, INTERVAL 1 MONTH){% endmacro %}

{% macro format_month(x) %}{{ return(adapter.dispatch('format_month', 'memphis_events')(x)) }}{% endmacro %}
{% macro default__format_month(x) %}to_char({{ x }}, 'YYYY-MM'){% endmacro %}
{% macro bigquery__format_month(x) %}FORMAT_DATE('%Y-%m', {{ x }}){% endmacro %}

{# Today's date in a named time zone, evaluated each time the query runs. #}
{% macro today_in(tz) %}{{ return(adapter.dispatch('today_in', 'memphis_events')(tz)) }}{% endmacro %}
{% macro default__today_in(tz) %}(now() at time zone '{{ tz }}')::date{% endmacro %}
{% macro bigquery__today_in(tz) %}CURRENT_DATE('{{ tz }}'){% endmacro %}

{% macro subtract_days(x, n) %}{{ return(adapter.dispatch('subtract_days', 'memphis_events')(x, n)) }}{% endmacro %}
{% macro default__subtract_days(x, n) %}{{ x }} - {{ n }}{% endmacro %}
{% macro bigquery__subtract_days(x, n) %}DATE_SUB({{ x }}, INTERVAL {{ n }} DAY){% endmacro %}


{# ---- aggregates and casts ------------------------------------------------------------------- #}

{% macro as_int(x) %}{{ return(adapter.dispatch('as_int', 'memphis_events')(x)) }}{% endmacro %}
{% macro default__as_int(x) %}{{ x }}::int{% endmacro %}
{% macro bigquery__as_int(x) %}CAST({{ x }} AS INT64){% endmacro %}

{# count(expr) over only the rows where cond is true. #}
{% macro count_where(expr, cond) %}{{ return(adapter.dispatch('count_where', 'memphis_events')(expr, cond)) }}{% endmacro %}
{% macro default__count_where(expr, cond) %}(count({{ expr }}) filter (where {{ cond }})){% endmacro %}
{% macro bigquery__count_where(expr, cond) %}COUNTIF(({{ cond }}) AND {{ expr }} IS NOT NULL){% endmacro %}

{% macro any_true(cond) %}{{ return(adapter.dispatch('any_true', 'memphis_events')(cond)) }}{% endmacro %}
{% macro default__any_true(cond) %}bool_or({{ cond }}){% endmacro %}
{% macro bigquery__any_true(cond) %}LOGICAL_OR({{ cond }}){% endmacro %}

{# a / b rounded to 4 places as a float, NULL when b is 0. Decimal arithmetic on both engines so ties round alike. #}
{% macro share(a, b) %}{{ return(adapter.dispatch('share', 'memphis_events')(a, b)) }}{% endmacro %}
{% macro default__share(a, b) %}round({{ a }}::numeric / nullif({{ b }}, 0), 4)::float{% endmacro %}
{% macro bigquery__share(a, b) %}CAST(ROUND(SAFE_DIVIDE(CAST({{ a }} AS NUMERIC), {{ b }}), 4) AS FLOAT64){% endmacro %}


{# ---- the AI keyword match ------------------------------------------------------------------- #}

{# Case-insensitive whole-word match. The pattern is written once, in Postgres syntax (\m ... \M word
   boundaries), because the API's AI_KEYWORD_PATTERN is canonical and tests/test_dbt_parity.py requires
   the dbt var to equal it. BigQuery's regex engine (RE2) has no \m or \M, so here they become \b. #}
{% macro name_matches(col, pattern) %}{{ return(adapter.dispatch('name_matches', 'memphis_events')(col, pattern)) }}{% endmacro %}
{% macro default__name_matches(col, pattern) %}{{ col }} ~* '{{ pattern }}'{% endmacro %}
{% macro bigquery__name_matches(col, pattern) %}REGEXP_CONTAINS({{ col }}, r'(?i){{ pattern | replace('\\m', '\\b') | replace('\\M', '\\b') }}'){% endmacro %}

{# An AI event: in the AI category, OR the name contains a keyword as a whole word. #}
{% macro is_ai_event(category_col, name_col) %}{{ category_col }} = '{{ var("ai_category") }}' or {{ name_matches(name_col, var("ai_keyword_pattern")) }}{% endmacro %}

{# Only the keyword matched: the event is NOT in the AI category. #}
{% macro is_ai_keyword_only(category_col, name_col) %}{{ category_col }} <> '{{ var("ai_category") }}' and {{ name_matches(name_col, var("ai_keyword_pattern")) }}{% endmacro %}
