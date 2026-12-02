-- One row per 8-K item: the dated, primary-source record of corporate events
-- (5.02 officer/director changes, 1.01 material agreements, 2.06 impairments,
-- 2.02 results...). The item code and filing date are the fact; nothing is
-- read from the filing body. 9.01 (exhibits only) is dropped as noise.
with f as (
    select ticker, accn, form, filed, report_date, url, items
    from {{ source('raw', 'corporate_events') }}
),
items as (
{% if target.type == 'postgres' %}
    select f.*, trim(i) as item_code
    from f, unnest(string_to_array(f.items, ',')) as i
{% else %}
    select f.*, trim(unnest(string_split(f.items, ','))) as item_code
    from f
{% endif %}
)
select
    i.ticker, i.accn, i.form, i.filed, i.report_date,
    i.item_code,
    coalesce(l.item_label, 'Item ' || i.item_code) as item_label,
    i.items as all_items,
    i.url
from items i
left join {{ ref('form_8k_items') }} l on l.item_code = i.item_code
where i.item_code <> '' and i.item_code <> '9.01'
