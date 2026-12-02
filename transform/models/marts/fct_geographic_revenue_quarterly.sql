-- Revenue by geography as each company reports it (e.g. China / Taiwan exposure).
-- One row per region and quarter: when a company renames its XBRL prefix
-- (fb: -> meta: in 2022), the same region appears under two members, and the
-- later filing wins.
with g as (
    select q.*,
           row_number() over (partition by q.ticker, q.member_name, q.end_date
                              order by q.filed desc, q.member desc) as rn
    from {{ ref('int_segment_quarterly') }} q
    where q.axis_kind = 'geography'
)
select
    g.ticker,
    g.member_name as region_raw,
    g.start_date as period_start,
    g.end_date as period_end,
    {{ calendar_quarter('g.end_date') }} as calendar_quarter,
    g.value as revenue,
    {{ safe_div('g.value', 'c.revenue') }} as share_of_company_revenue,
    g.derivation
from g
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = g.ticker and c.period_end = g.end_date
where g.rn = 1
