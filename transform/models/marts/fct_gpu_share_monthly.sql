-- GPU vendor share among Steam users. The survey lists only models above a
-- small threshold, so we publish both the raw sum of listed models and the
-- share of identified GPUs (renormalised), plus discrete-only share.
with m as (
    select * from {{ ref('fct_gpu_model_share_monthly') }}
),
months as (
    select month, sum(share_pct) as listed_total_pct,
           sum(case when not is_integrated then share_pct else 0 end) as listed_discrete_pct
    from m
    where vendor in ('NVIDIA', 'AMD', 'Intel')
    group by month
),
v as (
    select
        m.month,
        m.vendor,
        sum(m.share_pct) as share_pct,
        sum(case when not m.is_integrated then m.share_pct else 0 end) as discrete_share_pct,
        count(*) as n_models
    from m
    where m.vendor in ('NVIDIA', 'AMD', 'Intel')
    group by m.month, m.vendor
),
shares as (
    select
        v.month,
        v.vendor,
        v.share_pct,
        100 * {{ safe_div('v.share_pct', 'months.listed_total_pct') }} as share_of_identified_pct,
        100 * {{ safe_div('v.discrete_share_pct', 'months.listed_discrete_pct') }} as discrete_share_of_identified_pct,
        months.listed_total_pct,
        v.n_models
    from v
    join months on months.month = v.month
)
select
    s.*,
    s.share_of_identified_pct - pm.share_of_identified_pct as mom_change_pp,
    s.share_of_identified_pct - py.share_of_identified_pct as yoy_change_pp
from shares s
left join shares pm on pm.vendor = s.vendor and pm.month = {{ add_months('s.month', -1) }}
left join shares py on py.vendor = s.vendor and py.month = {{ add_months('s.month', -12) }}
