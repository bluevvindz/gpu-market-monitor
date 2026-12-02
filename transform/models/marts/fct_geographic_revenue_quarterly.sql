-- Revenue by geography as each company reports it (e.g. China / Taiwan exposure).
-- A region can be tagged on more than one geographic axis (or with a different
-- member spelling); keep one row per region and quarter, latest filing first.
with ranked as (
select
    q.ticker,
    q.member_name as region_raw,
    q.start_date as period_start,
    q.end_date as period_end,
    {{ calendar_quarter('q.end_date') }} as calendar_quarter,
    q.value as revenue,
    {{ safe_div('q.value', 'c.revenue') }} as share_of_company_revenue,
    q.derivation,
    row_number() over (partition by q.ticker, q.member_name, q.end_date
                       order by case when q.derivation = 'reported' then 0 else 1 end, q.filed desc, q.axis) as rn
from {{ ref('int_segment_quarterly') }} q
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = q.ticker and c.period_end = q.end_date
where q.axis_kind = 'geography'
)
select ticker, region_raw, period_start, period_end, calendar_quarter, revenue, share_of_company_revenue, derivation
from ranked
where rn = 1
