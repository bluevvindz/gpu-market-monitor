-- One row per company x fiscal quarter, wide, with growth and TTM.
with q as (
    select ticker, metric, start_date, end_date, value, derivation, accn, filed
    from {{ ref('int_edgar_quarterly') }}
),
periods as (
    -- a quarter exists when revenue or capex is known for it
    select ticker, end_date, max(start_date) as start_date, max(filed) as last_filed
    from q
    where metric in ('revenue', 'capex')
    group by ticker, end_date
),
wide as (
    select
        p.ticker,
        p.start_date as period_start,
        p.end_date as period_end,
        p.last_filed,
        max(case when q.metric = 'revenue' then q.value end) as revenue,
        max(case when q.metric = 'cost_of_revenue' then q.value end) as cost_of_revenue,
        max(case when q.metric = 'gross_profit' then q.value end) as gross_profit_reported,
        max(case when q.metric = 'rnd_expense' then q.value end) as rnd_expense,
        max(case when q.metric = 'operating_income' then q.value end) as operating_income,
        max(case when q.metric = 'net_income' then q.value end) as net_income,
        max(case when q.metric = 'capex' then q.value end) as capex,
        max(case when q.metric = 'revenue' then q.derivation end) as revenue_derivation
    from periods p
    left join q on q.ticker = p.ticker and q.end_date = p.end_date
    group by p.ticker, p.start_date, p.end_date, p.last_filed
),
wide_dedup as (
    -- Old filings occasionally tag the same quarter with end dates a day apart
    -- (NVIDIA 2010: Jul 31 vs Aug 1). Keep one row per company and calendar
    -- quarter: the one with the most metrics, then the latest filing.
    select * from (
        select w.*,
               row_number() over (
                   partition by w.ticker, {{ calendar_quarter('w.period_end') }}
                   order by (case when w.revenue is not null then 1 else 0 end
                             + case when w.capex is not null then 1 else 0 end
                             + case when w.net_income is not null then 1 else 0 end) desc,
                            w.last_filed desc, w.period_end desc
               ) as rn
        from wide w
    ) x
    where rn = 1
),
inst as (
    select
        ticker, end_date,
        max(case when metric = 'inventory' then value end) as inventory,
        max(case when metric = 'cash' then value end) as cash
    from {{ ref('int_edgar_instants') }}
    group by ticker, end_date
),
enriched as (
    select
        w.ticker,
        w.period_start,
        w.period_end,
        {{ calendar_quarter('w.period_end') }} as calendar_quarter,
        {{ nearest_month_end('w.period_end') }} as fiscal_month_end,
        c.fiscal_year_end_month,
        w.revenue,
        coalesce(w.gross_profit_reported, w.revenue - w.cost_of_revenue) as gross_profit,
        w.rnd_expense,
        w.operating_income,
        w.net_income,
        w.capex,
        i.inventory,
        i.cash,
        w.revenue_derivation,
        w.last_filed
    from wide_dedup w
    join {{ ref('dim_company') }} c on c.ticker = w.ticker
    left join inst i on i.ticker = w.ticker and i.end_date = w.period_end
),
fiscal as (
    select
        *,
        cast(extract(year from fiscal_month_end) as integer)
          + case when cast(extract(month from fiscal_month_end) as integer) > fiscal_year_end_month then 1 else 0 end
          as fiscal_year,
        cast(floor(((cast(extract(month from fiscal_month_end) as integer) - fiscal_year_end_month + 11) % 12) / 3) as integer) + 1
          as fiscal_quarter
    from enriched
),
with_ttm as (
    select
        f.*,
        sum(revenue) over w4 as revenue_4q_sum,
        sum(capex) over w4 as capex_4q_sum,
        count(revenue) over w4 as revenue_4q_n,
        count(capex) over w4 as capex_4q_n,
        min(calendar_quarter) over w4 as first_q_in_window
    from fiscal f
    window w4 as (partition by ticker order by period_end rows between 3 preceding and current row)
)
select
    cur.ticker,
    cur.period_start,
    cur.period_end,
    cur.calendar_quarter,
    cast(extract(year from cur.calendar_quarter) as integer) as calendar_year,
    cast(extract(quarter from cur.calendar_quarter) as integer) as calendar_q,
    cur.fiscal_year,
    cur.fiscal_quarter,
    'FY' || cast(cur.fiscal_year as varchar) || ' Q' || cast(cur.fiscal_quarter as varchar) as fiscal_label,
    cur.revenue,
    cur.gross_profit,
    {{ safe_div('cur.gross_profit', 'cur.revenue') }} as gross_margin,
    cur.operating_income,
    {{ safe_div('cur.operating_income', 'cur.revenue') }} as operating_margin,
    cur.net_income,
    cur.rnd_expense,
    cur.capex,
    cur.inventory,
    cur.cash,
    {{ safe_div('cur.revenue - prev_y.revenue', 'prev_y.revenue') }} as revenue_yoy,
    {{ safe_div('cur.revenue - prev_q.revenue', 'prev_q.revenue') }} as revenue_qoq,
    case when cur.revenue_4q_n = 4 and cur.first_q_in_window = {{ add_months('cur.calendar_quarter', -9) }}
         then cur.revenue_4q_sum end as revenue_ttm,
    case when cur.capex_4q_n = 4 and cur.first_q_in_window = {{ add_months('cur.calendar_quarter', -9) }}
         then cur.capex_4q_sum end as capex_ttm,
    cur.revenue_derivation,
    cur.last_filed
from with_ttm cur
left join with_ttm prev_y
       on prev_y.ticker = cur.ticker and prev_y.calendar_quarter = {{ add_months('cur.calendar_quarter', -12) }}
left join with_ttm prev_q
       on prev_q.ticker = cur.ticker and prev_q.calendar_quarter = {{ add_months('cur.calendar_quarter', -3) }}
