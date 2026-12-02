-- Earnings press releases with headline figures parsed from the text.
-- A quarter is public from the release date (filed), often weeks before the
-- 10-Q. revenue_usd is basis 'press_release' until XBRL arrives; xbrl_revenue
-- and press_vs_xbrl_pct show the check once it does.
with r as (
    select ticker, accn, filed, report_date, url, title, chars,
           revenue_usd, period_end, guide_low_usd, guide_high_usd, parse_note,
           {{ calendar_quarter('period_end') }} as calendar_quarter
    from {{ source('raw', 'earnings_releases') }}
)
select
    r.ticker, r.accn, r.filed, r.report_date, r.url, r.title, r.chars,
    r.period_end, r.calendar_quarter,
    r.revenue_usd,
    'press_release' as revenue_basis,
    r.guide_low_usd,
    r.guide_high_usd,
    (r.guide_low_usd + r.guide_high_usd) / 2 as guide_mid_usd,
    r.parse_note,
    c.revenue as xbrl_revenue,
    100 * {{ safe_div('r.revenue_usd - c.revenue', 'c.revenue') }} as press_vs_xbrl_pct,
    row_number() over (partition by r.ticker order by r.filed desc) as recency_rank
from r
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = r.ticker and c.calendar_quarter = r.calendar_quarter
