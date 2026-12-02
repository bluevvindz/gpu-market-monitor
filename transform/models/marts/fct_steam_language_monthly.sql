-- Steam survey respondents by client language, monthly. A control for the
-- survey's sampling swings: when the Simplified Chinese share jumps, GPU
-- shares move with it (China skews to older/cheaper NVIDIA cards), so a GPU
-- share move that coincides with a language swing is sampling, not market.
with l as (
    select month, item as language, pct as share_pct, origin, n_snapshots
    from {{ ref('int_steam_survey_latest') }}
    where page = 'main' and section = 'LANGUAGE'
)
select
    l.month,
    l.language,
    l.share_pct,
    l.share_pct - p.share_pct as change_pp,
    l.language = 'Simplified Chinese' as is_simplified_chinese,
    l.origin
from l
left join l p
       on p.language = l.language and p.month = {{ add_months('l.month', -1) }}
