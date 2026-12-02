{{ config(severity='warn') }}
select month, sum(share_pct) as total
from {{ ref('fct_cpu_vendor_share_monthly') }}
group by month
having abs(sum(share_pct) - 100) > 1.0
