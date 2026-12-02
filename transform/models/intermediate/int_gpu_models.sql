-- Classify each GPU name seen in the survey. Vendor comes from the icon the
-- live page shows, falling back to name rules for archived pages.
with names as (
    select item as gpu_model, max(vendor_hint) as vendor_hint
    from {{ ref('int_steam_survey_latest') }}
    where section = 'ALL VIDEO CARDS'
    group by item
)
select
    gpu_model,
    case
        when vendor_hint = 'nvidia' or lower(gpu_model) like 'nvidia%' or lower(gpu_model) like 'geforce%' then 'NVIDIA'
        when vendor_hint in ('amd', 'ati') or lower(gpu_model) like 'amd%' or lower(gpu_model) like 'ati %'
             or lower(gpu_model) like 'radeon%' then 'AMD'
        when vendor_hint = 'intel' or lower(gpu_model) like 'intel%' then 'Intel'
        when lower(gpu_model) = 'other' then 'Unlisted'
        else 'Other'
    end as vendor,
    (lower(gpu_model) like '%laptop%' or lower(gpu_model) like '%mobile%' or lower(gpu_model) like '%max-q%') as is_laptop,
    (lower(gpu_model) like '%uhd%' or lower(gpu_model) like '%iris%' or lower(gpu_model) like '%hd graphics%'
        or lower(gpu_model) = 'amd radeon graphics' or lower(gpu_model) like '%vega%graphics%'
        or lower(gpu_model) like '%radeon(tm) graphics%' or lower(gpu_model) like '%radeon 7%m%'
        or lower(gpu_model) like '%radeon 8%m%') as is_integrated
from names
