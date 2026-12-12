-- Classify each GPU name seen in the survey. Vendor comes from the icon the
-- live page shows, falling back to name rules for archived pages.
-- Names are compared after dropping (TM)/(R) marks and extra spaces, so
-- "AMD Radeon (TM) Graphics" and "AMD Radeon(TM) Graphics" classify alike (audit 14).
with names as (
    select item as gpu_model, max(vendor_hint) as vendor_hint
    from {{ ref('int_steam_survey_latest') }}
    where section = 'ALL VIDEO CARDS'
    group by item
),
normed as (
    select gpu_model, vendor_hint,
           trim(regexp_replace(regexp_replace(lower(gpu_model), '\(tm\)|\(r\)|™|®', '', 'g'), '\s+', ' ', 'g')) as norm
    from names
),
classed as (
    select
        gpu_model,
        norm,
        case
            when vendor_hint = 'nvidia' or norm like 'nvidia%' or norm like 'geforce%' then 'NVIDIA'
            when vendor_hint in ('amd', 'ati') or norm like 'amd%' or norm like 'ati %'
                 or norm like 'radeon%' then 'AMD'
            when vendor_hint = 'intel' or norm like 'intel%' then 'Intel'
            when norm = 'other' then 'Unlisted'
            else 'Other'
        end as vendor
    from normed
)
select
    gpu_model,
    vendor,
    (norm like '%laptop%' or norm like '%mobile%' or norm like '%max-q%') as is_laptop,
    -- Names that can't tell integrated graphics from a card: Intel uses "Arc Graphics" and plain
    -- "Graphics" for the graphics built into its recent laptop chips. Counted in neither group.
    ((vendor = 'Intel' and norm in ('intel graphics', 'intel arc graphics'))
     -- AMD "Dual Graphics": a processor's graphics paired with a small card, reported as one name
     or (vendor = 'AMD' and norm like '%g + %')) as is_ambiguous,
    (norm like '%uhd%' or norm like '%iris%' or norm like '%hd graphics%'
        or norm = 'amd radeon graphics' or norm like '%vega%graphics%'
        or norm like 'amd radeon r_ graphics' or norm like 'ati %g'
        -- AMD processor graphics of 2011-2014 (A-series "G"/"D" suffixes, E-series) and old chipset graphics
        or ((norm like '%radeon hd ____g' or norm like '%radeon hd ____d') and norm not like '%+%')
        or norm in ('amd radeon hd 6310', 'amd radeon hd 6320', 'amd radeon hd 7310', 'amd radeon hd 8330',
                    'amd radeon hd 8400', 'ati mobility radeon hd 4200', 'ati radeon hd 3200')
        or norm like '%radeon 7%m%' or norm like '%radeon 8%m%'
        -- Intel's only cards are Arc A- and B-series (and Arc Pro); every other Intel name is a
        -- chipset or processor graphics (Haswell, Ivy Bridge, G41 Express...)
        or (vendor = 'Intel' and norm not in ('intel graphics', 'intel arc graphics')
            and not (norm like 'intel arc a%' or norm like 'intel arc b%' or norm like '%arc pro%'))
    ) as is_integrated
from classed
