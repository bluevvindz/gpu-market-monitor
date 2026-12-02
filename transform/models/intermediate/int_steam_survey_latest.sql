-- The survey shows each month in ~5 consecutive snapshots. Keep the value from
-- the latest snapshot, and record how much it moved across snapshots
-- (Valve occasionally revises a month, e.g. after language-mix anomalies).
with ranked as (
    select
        *,
        row_number() over (partition by page, section, item, month order by snapshot_at desc) as rn,
        count(*) over (partition by page, section, item, month) as n_snapshots,
        max(pct) over (partition by page, section, item, month)
          - min(pct) over (partition by page, section, item, month) as revision_range_pp
    from {{ ref('stg_steam_survey') }}
)
select page, section, item, vendor_hint, month, pct, snapshot_id, origin, n_snapshots, revision_range_pp
from ranked
where rn = 1
