with s as (
    select b.series_id, r.series_name, r.survey, b.month, b.index_value
    from {{ ref('stg_bls_series') }} b
    left join {{ ref('bls_series') }} r on r.series_id = b.series_id
),
all_items as (
    select month, index_value as cpi_all from s where series_id = 'CUUR0000SA0'
)
select
    cur.series_id,
    cur.series_name,
    cur.survey,
    cur.month,
    cur.index_value,
    100 * {{ safe_div('cur.index_value - pm.index_value', 'pm.index_value') }} as mom_pct,
    100 * {{ safe_div('cur.index_value - py.index_value', 'py.index_value') }} as yoy_pct,
    -- inflation-adjusted: how the category moved relative to all items, YoY
    100 * ({{ safe_div('cur.index_value', 'py.index_value') }}
           / nullif({{ safe_div('a.cpi_all', 'ay.cpi_all') }}, 0) - 1) as real_yoy_pct
from s cur
left join s pm on pm.series_id = cur.series_id and pm.month = {{ add_months('cur.month', -1) }}
left join s py on py.series_id = cur.series_id and py.month = {{ add_months('cur.month', -12) }}
left join all_items a on a.month = cur.month
left join all_items ay on ay.month = {{ add_months('cur.month', -12) }}
