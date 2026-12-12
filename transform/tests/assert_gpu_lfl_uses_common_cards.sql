-- Audit 05: a like-for-like change is measured on cards listed in both months, each month
-- re-based on those cards; vendor changes then sum to zero and coverage is reported.
select month, 'like-for-like changes do not net to zero' as problem
from {{ ref('fct_gpu_share_monthly') }}
where discrete_yoy_basis = 'like_for_like' and discrete_yoy_change_pp is not null
group by month
having abs(sum(discrete_yoy_change_pp)) > 0.001
union all
select month, 'like-for-like change without coverage'
from {{ ref('fct_gpu_share_monthly') }}
where discrete_yoy_basis = 'like_for_like' and discrete_yoy_change_pp is not null
  and (discrete_yoy_common_models is null or discrete_yoy_common_weight_pct is null)
