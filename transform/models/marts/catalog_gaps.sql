-- Desktop GPUs that Steam users have started using but that are missing from
-- seeds/gpu_catalog.csv (so they have no MSRP and no Keepa price tracking).
-- Read by the pipeline after each run; a non-empty result opens a GitHub issue.
-- Names are matched on a normalised key, e.g. 'NVIDIA GeForce RTX 5070 Ti' -> 'rtx5070ti'.
{% set norm -%}
regexp_replace(regexp_replace(lower(X),
    '(nvidia|geforce|amd|radeon|intel|\(r\)|\(tm\)|graphics|\s)', '', 'g'), '[^a-z0-9]', '', 'g')
{%- endset %}
with steam as (
    select
        gpu_model,
        vendor,
        min(month) as first_seen,
        max(month) as last_seen,
        max(case when month = (select max(month) from {{ ref('fct_gpu_model_share_monthly') }})
                 then share_pct end) as latest_share_pct
    from {{ ref('fct_gpu_model_share_monthly') }}
    where not is_laptop and not is_integrated and not is_ambiguous and vendor in ('NVIDIA', 'AMD', 'Intel')
    group by gpu_model, vendor
),
catalog as (
    select distinct {{ norm | replace('X', 'gpu_model') }} as k from {{ ref('gpu_catalog') }}
)
select s.gpu_model, s.vendor, s.first_seen, s.latest_share_pct
from steam s
where s.first_seen >= cast('2025-01-01' as date)
  and coalesce(s.latest_share_pct, 0) >= 0.05
  and {{ norm | replace('X', 's.gpu_model') }} not in (select k from catalog)
  -- iGPU names the laptop/integrated rules don't catch
  and lower(s.gpu_model) not in ('intel arc graphics', 'intel(r) graphics', 'amd radeon(tm) graphics')
