select
    ticker,
    cast(date as date) as trade_date,
    open,
    high,
    low,
    close,
    -- Only Yahoo's adjusted close is on a known basis; older Stooq rows copied the raw close (audit 23).
    case when provider = 'yahoo' then adj_close end as adj_close,
    volume,
    provider
from {{ source('raw', 'prices_daily') }}
where close is not null and close > 0
