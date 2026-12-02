-- Daily Amazon price of the retail controls (seeds/retail_controls.csv): desktop memory kits and
-- CPUs, lowest and median across tracked listings. Keepa-licensed: never exported as a dataset;
-- analytics turns it into monthly indexes (statistics) for the memory-squeeze section.
select
    p.price_date,
    p.gpu_model as product,
    k.product_type,
    k.capacity_gb,
    count(*) as listings_in_stock,
    min(p.price_usd) as min_price_usd,
    min(p.amazon_price_usd) as min_amazon_price_usd,
    {{ median_of('p.price_usd') }} as median_price_usd
from {{ ref('fct_gpu_prices_daily') }} p
join {{ ref('retail_controls') }} k on k.product = p.gpu_model
where p.vendor = 'Control' and p.price_usd is not null
group by p.price_date, p.gpu_model, k.product_type, k.capacity_gb
