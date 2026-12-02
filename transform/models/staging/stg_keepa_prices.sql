select
    asin,
    gpu_model,
    variant,
    vendor,
    board_partner,
    title,
    series,
    observed_at,
    cast(observed_at as date) as observed_date,
    price_usd
from {{ source('raw', 'keepa_prices') }}
