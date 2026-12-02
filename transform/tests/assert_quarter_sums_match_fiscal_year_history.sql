{{ config(severity='warn') }}
-- Full-history version of assert_quarter_sums_match_fiscal_year (warn only).
-- Derived quarters must add back to the reported fiscal-year revenue.
-- Catches YTD-differencing mistakes (wrong pairs joined, double counting).
-- Error-level for the last 3 years. Older years can legitimately differ
-- (restatements like Microsoft's FY2016 Windows 10 revenue change, tag
-- switches), so those are covered by the warn-level sibling test.
with fy as (
    select ticker, start_date, end_date, value,
           row_number() over (partition by ticker, end_date order by priority) as rn
    from {{ ref('int_edgar_facts_latest') }}
    where metric = 'revenue' and period_days between 350 and 380
),
best_fy as (
    select ticker, start_date, end_date, value from fy where rn = 1
),
q as (
    select ticker, period_start, period_end, revenue from {{ ref('fct_company_quarterly') }}
)
select f.ticker, f.end_date, f.value as fy_revenue, sum(q.revenue) as sum_quarters, count(*) as n
from best_fy f
join q on q.ticker = f.ticker and q.period_start >= f.start_date and q.period_end <= f.end_date
group by f.ticker, f.end_date, f.value
having count(*) = 4 and abs(sum(q.revenue) - f.value) > 0.01 * abs(f.value)
