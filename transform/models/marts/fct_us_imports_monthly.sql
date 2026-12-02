-- U.S. imports for the tracked HS codes: world total plus the main origins.
-- Not exported until census_trade.publish is true (codes validated).
select
    t.hs_code,
    c.label,
    t.month,
    t.cty_code,
    t.cty_name,
    t.general_value_usd,
    t.quantity,
    t.quantity_unit,
    {{ safe_div('t.general_value_usd', 't.quantity') }} as unit_value_usd
from {{ source('raw', 'census_trade') }} t
left join {{ ref('census_hs_codes') }} c on c.hs_code = t.hs_code
