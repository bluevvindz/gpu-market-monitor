-- The driver for the revenue forecast: what Microsoft, Alphabet, Amazon and
-- Meta spend on property & equipment (data centers, GPUs) each quarter.
-- Caveat: excludes finance leases, which are material for Microsoft.
with co as (
    select f.calendar_quarter, f.ticker, f.capex, f.capex_ttm
    from {{ ref('fct_company_quarterly') }} f
    join {{ ref('dim_company') }} c on c.ticker = f.ticker and c.role = 'hyperscaler'
    where f.capex is not null
),
complete_quarters as (
    -- only total a quarter once all four have reported it
    select calendar_quarter
    from co
    group by calendar_quarter
    having count(distinct ticker) = (select count(*) from {{ ref('dim_company') }} where role = 'hyperscaler')
),
total as (
    select co.calendar_quarter, 'TOTAL' as ticker, sum(co.capex) as capex,
           case when count(co.capex_ttm) = count(*) then sum(co.capex_ttm) end as capex_ttm
    from co
    join complete_quarters cq on cq.calendar_quarter = co.calendar_quarter
    group by co.calendar_quarter
),
unioned as (
    select calendar_quarter, ticker, capex, capex_ttm from co
    union all
    select calendar_quarter, ticker, capex, capex_ttm from total
)
select
    cur.calendar_quarter,
    cur.ticker,
    cur.capex,
    cur.capex_ttm,
    {{ safe_div('cur.capex - prev.capex', 'prev.capex') }} as capex_yoy,
    {{ safe_div('cur.capex_ttm - prev.capex_ttm', 'prev.capex_ttm') }} as capex_ttm_yoy
from unioned cur
left join unioned prev
       on prev.ticker = cur.ticker and prev.calendar_quarter = {{ add_months('cur.calendar_quarter', -12) }}
