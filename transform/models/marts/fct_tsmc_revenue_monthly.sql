-- TSMC monthly net revenue. A month's own report wins over the comparatives
-- quoted in later reports; later comparatives catch restatements.
with r as (
    select month, revenue_ntd_m, basis, filed,
           row_number() over (
               partition by month
               order by case when basis like 'reported%' then 0 else 1 end,
                        case when basis = 'reported' then 0 else 1 end, filed desc
           ) as rn
    from {{ source('raw', 'tsmc_revenue') }}
),
m as (select month, revenue_ntd_m, basis from r where rn = 1)
select
    cur.month,
    cur.revenue_ntd_m,
    cur.basis,
    100 * {{ safe_div('cur.revenue_ntd_m - pm.revenue_ntd_m', 'pm.revenue_ntd_m') }} as mom_pct,
    100 * {{ safe_div('cur.revenue_ntd_m - py.revenue_ntd_m', 'py.revenue_ntd_m') }} as yoy_pct,
    sum(cur.revenue_ntd_m) over (order by cur.month rows between 2 preceding and current row) as trailing_3m_ntd_m
from m cur
left join m pm on pm.month = {{ add_months('cur.month', -1) }}
left join m py on py.month = {{ add_months('cur.month', -12) }}
