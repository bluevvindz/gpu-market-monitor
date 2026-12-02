-- Daily Amazon street price per GPU model and memory variant, aggregated over
-- the listings Keepa tracks, compared with the US launch MSRP. This is the only
-- Keepa-derived table that may be published (and only when
-- keepa.publish_derived is true): no per-listing prices or ASINs.
with l as (
    select price_date, gpu_model, variant, price_usd, amazon_price_usd
    from {{ ref('fct_gpu_prices_daily') }}
    where price_usd is not null and gpu_model is not null
),
agg as (
    select
        price_date,
        gpu_model,
        variant,
        count(*) as listings_in_stock,
        count(amazon_price_usd) as amazon_listings,
        min(price_usd) as min_price_usd,
        {{ median_of('price_usd') }} as median_price_usd
    from l
    group by price_date, gpu_model, variant
)
-- A model-day backed by a single third-party seller is one listing's asking price, not a
-- street price (e.g. end-of-life Arc A770 at $1,069). Keep it only when Amazon itself sells
-- the card or at least two listings priced it.
select
    a.price_date,
    a.gpu_model,
    a.variant,
    c.vendor,
    c.generation,
    c.msrp_usd,
    a.listings_in_stock,
    a.amazon_listings,
    a.min_price_usd,
    a.median_price_usd,
    100 * {{ safe_div('a.min_price_usd - c.msrp_usd', 'c.msrp_usd') }} as min_vs_msrp_pct,
    100 * {{ safe_div('a.median_price_usd - c.msrp_usd', 'c.msrp_usd') }} as median_vs_msrp_pct
from agg a
join {{ ref('gpu_catalog') }} c
  on c.gpu_model = a.gpu_model and c.variant = a.variant
where a.listings_in_stock >= 2 or a.amazon_listings >= 1
