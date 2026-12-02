-- Daily Amazon price per GPU listing from Keepa change events, carried
-- forward until the next change. Empty until Keepa is enabled.
-- Per-listing Keepa data: licensed, kept private, never exported.
with ev as (
    select asin, gpu_model, variant, vendor, board_partner, series, observed_date, price_usd,
           row_number() over (partition by asin, series, observed_date order by observed_at desc) as rn
    from {{ ref('stg_keepa_prices') }}
),
daily_last as (
    select asin, gpu_model, variant, vendor, board_partner, series, observed_date, price_usd,
           lead(observed_date) over (partition by asin, series order by observed_date) as next_date
    from ev where rn = 1
),
filled as (
    select d.date_day, e.asin, e.gpu_model, e.variant, e.vendor, e.board_partner, e.series, e.price_usd
    from daily_last e
    join {{ ref('dim_date') }} d
      on d.date_day >= e.observed_date
     and (e.next_date is null or d.date_day < e.next_date)
)
select
    date_day as price_date,
    asin,
    max(gpu_model) as gpu_model,
    max(variant) as variant,
    max(vendor) as vendor,
    max(board_partner) as board_partner,
    max(case when series = 'amazon' then price_usd end) as amazon_price_usd,
    max(case when series = 'new_3p' then price_usd end) as new_3p_price_usd,
    max(case when series = 'buy_box' then price_usd end) as buy_box_price_usd,
    coalesce(max(case when series = 'buy_box' then price_usd end),
             max(case when series = 'amazon' then price_usd end),
             max(case when series = 'new_3p' then price_usd end)) as price_usd,
    (count(price_usd) > 0) as in_stock
from filled
group by date_day, asin
