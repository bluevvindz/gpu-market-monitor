select
    snapshot_id,
    snapshot_at,
    origin,
    page,
    upper(trim(section)) as section,
    trim(item) as item,
    lower(vendor_hint) as vendor_hint,
    cast(month as date) as month,
    pct,
    fetched_at
from {{ source('raw', 'steam_survey') }}
where pct is not null
