select
    ticker,
    cast(date as date) as trade_date,
    open,
    high,
    low,
    close,
    coalesce(adj_close, close) as adj_close,
    volume,
    provider
from {{ source('raw', 'prices_daily') }}
where close is not null and close > 0
