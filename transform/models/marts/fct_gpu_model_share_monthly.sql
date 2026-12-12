select
    s.month,
    s.item as gpu_model,
    g.vendor,
    g.is_laptop,
    g.is_integrated,
    g.is_ambiguous,
    rl.first_month as relabelled_since,
    s.pct as share_pct,
    rank() over (partition by s.month order by s.pct desc) as share_rank,
    s.pct - p.pct as mom_change_pp,
    s.n_snapshots,
    s.revision_range_pp,
    s.origin
from {{ ref('int_steam_survey_latest') }} s
join {{ ref('int_gpu_models') }} g on g.gpu_model = s.item
left join {{ ref('steam_gpu_relabels') }} rl on rl.gpu_model = s.item
left join {{ ref('int_steam_survey_latest') }} p
       on p.section = s.section and p.item = s.item and p.month = {{ add_months('s.month', -1) }}
where s.section = 'ALL VIDEO CARDS'
  and g.vendor <> 'Unlisted'
