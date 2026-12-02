-- Weekly summary of fct_gpu_model_prices_daily: what the site charts. Keepa
-- data may be displayed, not redistributed, so this (not the daily table) is
-- what goes into the display file.
select
    {{ trunc_to('week', 'price_date') }} as week,
    gpu_model,
    variant,
    max(vendor) as vendor,
    max(msrp_usd) as msrp_usd,
    min(min_price_usd) as min_price_usd,
    {{ median_of('median_price_usd') }} as median_price_usd,
    100 * {{ safe_div(median_of('median_price_usd') ~ ' - max(msrp_usd)', 'max(msrp_usd)') }} as median_vs_msrp_pct,
    avg(listings_in_stock) as avg_listings_in_stock
from {{ ref('fct_gpu_model_prices_daily') }}
group by 1, gpu_model, variant
