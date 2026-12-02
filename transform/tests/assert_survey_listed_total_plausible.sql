-- Listed models can't exceed 100% of users; a total over 100.5 means the
-- scraper double-counted a section or mis-assigned months.
select month, listed_total_pct
from {{ ref('fct_gpu_share_monthly') }}
where listed_total_pct > 100.5
