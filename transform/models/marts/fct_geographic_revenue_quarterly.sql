-- Revenue by geography as each company reports it (e.g. China / Taiwan exposure).
select
    q.ticker,
    q.member_name as region_raw,
    q.start_date as period_start,
    q.end_date as period_end,
    {{ calendar_quarter('q.end_date') }} as calendar_quarter,
    q.value as revenue,
    {{ safe_div('q.value', 'c.revenue') }} as share_of_company_revenue,
    q.derivation
from {{ ref('int_segment_quarterly') }} q
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = q.ticker and c.period_end = q.end_date
where q.axis_kind = 'geography'
