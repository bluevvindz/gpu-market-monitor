-- Reportable segments should add up to company revenue (within 2%, since
-- some companies report "all other" or eliminations outside the segments).
{{ config(severity='warn') }}
with s as (
    select ticker, period_end, sum(revenue) as seg_total
    from {{ ref('fct_segment_revenue_quarterly') }}
    where axis_kind = 'segment' and segment_group <> 'legacy'
    group by ticker, period_end
)
select s.ticker, s.period_end, s.seg_total, c.revenue
from s
join {{ ref('fct_company_quarterly') }} c on c.ticker = s.ticker and c.period_end = s.period_end
where abs(s.seg_total - c.revenue) > 0.02 * c.revenue
