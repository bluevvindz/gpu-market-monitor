-- Identified vendor shares must renormalise to 100% each month.
select month, sum(share_of_identified_pct) as total
from {{ ref('fct_gpu_share_monthly') }}
group by month
having abs(sum(share_of_identified_pct) - 100) > 0.01
