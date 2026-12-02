-- GPU vendor share among Steam users. The survey lists only models above a
-- small threshold, so we publish both the raw sum of listed models and the
-- share of identified GPUs (renormalised), plus discrete-only share.
with m as (
    select * from {{ ref('fct_gpu_model_share_monthly') }}
),
months as (
    select month, sum(share_pct) as listed_total_pct,
           sum(case when not is_integrated then share_pct else 0 end) as listed_discrete_pct,
           -- like-for-like: cards Valve later split out of a pooled line stay in that line's class
           sum(case when not is_integrated and relabelled_since is null then share_pct else 0 end) as listed_discrete_lfl_pct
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
        sum(case when not m.is_integrated and m.relabelled_since is null then m.share_pct else 0 end) as discrete_lfl_pct,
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
        100 * {{ safe_div('v.discrete_lfl_pct', 'months.listed_discrete_lfl_pct') }} as discrete_lfl_share_of_identified_pct,
        months.listed_total_pct,
        v.n_models
    from v
    join months on months.month = v.month
),
-- Sampling swings: Valve's sample shifts some months (e.g. Feb 2026 NVIDIA
-- +9.7 pp, then -10.8 pp the month after). A month is flagged when a vendor's
-- share sits 2.5+ pp away from the average of the surviving months either side
-- AND those two neighbours agree with each other (a spike that reverts, not a
-- level change). The latest month can't be confirmed yet: a 2.5+ pp jump
-- there is flagged provisionally.
nb as (
    select s.*,
           lag(s.share_pct) over w as prev_pct,
           lead(s.share_pct) over w as next_pct
    from shares s
    window w as (partition by s.vendor order by s.month)
),
month_flags as (
    select month,
           max(case when prev_pct is not null and next_pct is not null
                     and abs(share_pct - (prev_pct + next_pct) / 2) >= 2.5
                     and abs(next_pct - prev_pct) < 0.5 * abs(share_pct - (prev_pct + next_pct) / 2)
                    then 1
                    when next_pct is null and prev_pct is not null and abs(share_pct - prev_pct) >= 2.5
                    then 1 else 0 end) = 1 as is_survey_anomaly,
           max(case when next_pct is null then 1 else 0 end) = 1 as is_latest
    from nb
    group by month
),
flagged as (
    select s.*, f.is_survey_anomaly
    from shares s join month_flags f on f.month = s.month
),
-- month-over-month is measured against the last clean month, so the month
-- after a glitch doesn't report the glitch reverting as a market move
prev_clean as (
    select a.month, a.vendor, max(b.month) as prev_month
    from flagged a
    join flagged b on b.vendor = a.vendor and b.month < a.month and not b.is_survey_anomaly
    group by a.month, a.vendor
)
-- Every change column is on the same basis as the value next to it:
-- share_pct (share of all Steam GPUs) -> mom_change_pp / yoy_change_pp;
-- share_of_identified_pct -> identified_mom_change_pp / identified_yoy_change_pp;
-- discrete_share_of_identified_pct -> discrete_mom_change_pp / discrete_yoy_change_pp.
-- Changes are null for flagged months and for comparisons with a flagged month.
-- Discrete changes that span a relabel (seed steam_gpu_relabels, e.g. May 2026 when Valve split
-- RX 9070 XT / 9060 XT out of "AMD Radeon(TM) Graphics") are measured like for like, on the
-- pre-relabel classification, so the relabel itself is not reported as a market move.
-- share_pct and share_of_identified_pct include integrated GPUs, so a relabel doesn't move them.
, breaks as (
    select distinct first_month from {{ ref('steam_gpu_relabels') }}
),
window_breaks as (
    select s.vendor, s.month,
           max(case when b.first_month > pm.month then b.first_month end) as mom_break,
           max(case when b.first_month > {{ add_months('s.month', -12) }} then b.first_month end) as yoy_break
    from flagged s
    left join prev_clean pc on pc.vendor = s.vendor and pc.month = s.month
    left join flagged pm on pm.vendor = s.vendor and pm.month = pc.prev_month
    join breaks b on b.first_month <= s.month
    group by s.vendor, s.month
)
select
    s.*,
    case when not s.is_survey_anomaly then s.share_pct - pm.share_pct end as mom_change_pp,
    case when not s.is_survey_anomaly and not py.is_survey_anomaly then s.share_pct - py.share_pct end as yoy_change_pp,
    case when not s.is_survey_anomaly then s.share_of_identified_pct - pm.share_of_identified_pct end as identified_mom_change_pp,
    case when not s.is_survey_anomaly and not py.is_survey_anomaly
         then s.share_of_identified_pct - py.share_of_identified_pct end as identified_yoy_change_pp,
    case when s.is_survey_anomaly then null
         when lb.mom_break is not null then s.discrete_lfl_share_of_identified_pct - pm.discrete_lfl_share_of_identified_pct
         else s.discrete_share_of_identified_pct - pm.discrete_share_of_identified_pct end as discrete_mom_change_pp,
    case when s.is_survey_anomaly or py.is_survey_anomaly then null
         when lb.yoy_break is not null then s.discrete_lfl_share_of_identified_pct - py.discrete_lfl_share_of_identified_pct
         else s.discrete_share_of_identified_pct - py.discrete_share_of_identified_pct end as discrete_yoy_change_pp,
    case when lb.yoy_break is not null then 'like_for_like' else 'as_listed' end as discrete_yoy_basis,
    lb.yoy_break as discrete_yoy_spans_relabel
from flagged s
left join prev_clean pc on pc.vendor = s.vendor and pc.month = s.month
left join flagged pm on pm.vendor = s.vendor and pm.month = pc.prev_month
left join flagged py on py.vendor = s.vendor and py.month = {{ add_months('s.month', -12) }}
left join window_breaks lb on lb.vendor = s.vendor and lb.month = s.month
