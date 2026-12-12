-- Audit 05: a like-for-like year-on-year change counts only cards listed under the same name in
-- both months, each month re-based on those cards. Recomputed here independently (name INTERSECT,
-- then shares) and compared with the mart; vendor changes must also net to zero.
with d as (
    select month, gpu_model, vendor, share_pct
    from {{ ref('fct_gpu_model_share_monthly') }}
    where vendor in ('NVIDIA', 'AMD', 'Intel') and not is_integrated and not is_ambiguous
),
lfl as (
    select month, vendor, discrete_yoy_change_pp, discrete_yoy_common_models
    from {{ ref('fct_gpu_share_monthly') }}
    where discrete_yoy_basis = 'like_for_like' and discrete_yoy_change_pp is not null
),
months as (select distinct month from lfl),
common as (
    select m.month, x.gpu_model
    from months m
    join (select month, gpu_model from d) x on x.month = m.month
    where x.gpu_model in (select gpu_model from d d2 where d2.month = {{ add_months('m.month', -12) }})
),
now_s as (
    select c.month, d.vendor, sum(d.share_pct) as v, count(*) as n
    from common c join d on d.month = c.month and d.gpu_model = c.gpu_model group by c.month, d.vendor
),
then_s as (
    select c.month, d.vendor, sum(d.share_pct) as v
    from common c join d on d.month = {{ add_months('c.month', -12) }} and d.gpu_model = c.gpu_model group by c.month, d.vendor
),
tot as (select month, sum(v) as t from now_s group by month),
tot_then as (select month, sum(v) as t from then_s group by month),
expect as (
    select n.month, n.vendor, 100 * n.v / t.t - 100 * p.v / tp.t as change_pp
    from now_s n join then_s p on p.month = n.month and p.vendor = n.vendor
    join tot t on t.month = n.month join tot_then tp on tp.month = n.month
)
select l.month, l.vendor, 'mart change differs from an independent recomputation' as problem
from lfl l left join expect e on e.month = l.month and e.vendor = l.vendor
where e.change_pp is null or abs(l.discrete_yoy_change_pp - e.change_pp) > 0.0005
union all
select month, null, 'like-for-like changes do not net to zero'
from lfl group by month having abs(sum(discrete_yoy_change_pp)) > 0.001
union all
select l.month, l.vendor, 'common-card count differs'
from lfl l join (select month, count(*) as n from common group by month) c on c.month = l.month
where l.discrete_yoy_common_models <> c.n
