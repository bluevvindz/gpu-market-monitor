{#
  Turn XBRL duration facts into clean quarterly values.

  10-Qs report income-statement items as 3-month AND year-to-date values, cash
  flow items (capex) only year-to-date, and 10-Ks only the full year. So a
  quarter is either reported directly (80-100 day period) or derived as
  YTD(n) - YTD(n-1) for two periods sharing a start date ~one quarter apart.
  That one rule yields Q2/Q3 from YTD cash flows and Q4 from FY - 9M.
  Directly reported values win; then concept priority; then the latest filing.

  relation must expose: start_date, end_date, value, filed, accn, priority,
  plus the partition columns.
#}
{% macro quarterize(relation, partition_cols) %}
{%- set pc = partition_cols | join(', ') -%}
{%- set join_on -%}
    {% for c in partition_cols %}a.{{ c }} is not distinct from b.{{ c }} and {% endfor %}a.concept = b.concept
{%- endset %}
with facts as (
    select * from {{ relation }} where start_date is not null
),
direct as (
    select {{ pc }}, concept, priority, start_date, end_date, value, filed, accn,
           'reported' as derivation
    from facts
    where {{ days_between('start_date', 'end_date') }} between 80 and 100
),
derived as (
    select {% for c in partition_cols %}a.{{ c }}, {% endfor %}a.concept, a.priority,
           {{ add_days('b.end_date', 1) }} as start_date, a.end_date,
           a.value - b.value as value,
           a.filed, a.accn, 'ytd_difference' as derivation
    from facts a
    join facts b
      on {{ join_on }}
     and a.start_date = b.start_date
     and {{ days_between('b.end_date', 'a.end_date') }} between 80 and 100
    where {{ days_between('a.start_date', 'a.end_date') }} > 100
),
candidates as (
    select * from direct
    union all
    select * from derived
),
ranked as (
    select *,
           row_number() over (
               partition by {{ pc }}, end_date
               order by case when derivation = 'reported' then 0 else 1 end, priority, filed desc
           ) as rn
    from candidates
)
select {{ pc }}, concept, start_date, end_date, value, filed, accn, derivation
from ranked
where rn = 1
{% endmacro %}
