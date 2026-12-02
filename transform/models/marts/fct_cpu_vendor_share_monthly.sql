-- Windows section only (Steam also lists OSX and Linux vendor splits). Very old
-- pages had a single unlabelled section; prefer the Windows one when both exist.
with picked as (
    select *,
           dense_rank() over (partition by month order by case when section = 'PROCESSOR VENDOR (WINDOWS)' then 0 else 1 end) as pref
    from {{ ref('int_steam_survey_latest') }}
    where section in ('PROCESSOR VENDOR (WINDOWS)', 'PROCESSOR VENDOR')
),
base as (
    select
        month,
        case
            when item = 'GenuineIntel' then 'Intel'
            when item = 'AuthenticAMD' then 'AMD'
            else 'Other'
        end as vendor,
        pct
    from picked
    where pref = 1
),
agg as (
    select month, vendor, sum(pct) as share_pct from base group by month, vendor
)
select
    a.month,
    a.vendor,
    a.share_pct,
    a.share_pct - pm.share_pct as mom_change_pp,
    a.share_pct - py.share_pct as yoy_change_pp
from agg a
left join agg pm on pm.vendor = a.vendor and pm.month = {{ add_months('a.month', -1) }}
left join agg py on py.vendor = a.vendor and py.month = {{ add_months('a.month', -12) }}
