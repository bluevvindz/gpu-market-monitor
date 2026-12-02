-- Daily Amazon price of desktop memory kits (seeds/memory_kits.csv), lowest and median
-- across tracked listings. Keepa-licensed: never exported as a dataset; analytics turns it
-- into a monthly index (a statistic) for the memory-squeeze chart.
select
    p.price_date,
    p.gpu_model as kit,
    k.memory_type,
    k.capacity_gb,
    count(*) as listings_in_stock,
    min(p.price_usd) as min_price_usd,
    {{ median_of('p.price_usd') }} as median_price_usd
from {{ ref('fct_gpu_prices_daily') }} p
join {{ ref('memory_kits') }} k on k.kit = p.gpu_model
where p.vendor = 'Memory' and p.price_usd is not null
group by p.price_date, p.gpu_model, k.memory_type, k.capacity_gb
