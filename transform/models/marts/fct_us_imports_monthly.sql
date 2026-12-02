-- U.S. imports for the tracked HS codes, by origin.
-- geo_level: 'world' (the total), 'region' (continent rows like 5XXX Asia) or
-- 'group' (EU, USMCA, ASEAN...): those overlap the countries, so sum only
-- geo_level = 'country' rows, or read the 'world' row directly.
select
    t.hs_code,
    c.label,
    t.month,
    t.cty_code,
    t.cty_name,
    case when t.cty_code = '-' then 'world'
         when t.cty_code like '%X%' then 'region'
         when t.cty_code like '0%' then 'group'
         else 'country' end as geo_level,
    t.general_value_usd,
    t.quantity,
    t.quantity_unit,
    {{ safe_div('t.general_value_usd', 't.quantity') }} as unit_value_usd
from {{ source('raw', 'census_trade') }} t
left join {{ ref('census_hs_codes') }} c on c.hs_code = t.hs_code
