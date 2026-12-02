{{ config(severity='warn') }}
-- A press-release headline that disagrees with the later 10-Q by more than 2%
-- usually means the parser grabbed the wrong sentence (or a segment figure).
select ticker, accn, period_end, revenue_usd, xbrl_revenue, press_vs_xbrl_pct
from {{ ref('fct_earnings_releases') }}
where press_vs_xbrl_pct is not null and abs(press_vs_xbrl_pct) > 2
