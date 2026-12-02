with p as (
    select
        ticker, trade_date, close, adj_close, volume, provider,
        lag(adj_close) over (partition by ticker order by trade_date) as prev_adj_close
    from {{ ref('stg_prices_daily') }}
)
select
    ticker,
    trade_date,
    close,
    adj_close,
    volume,
    {{ safe_div('adj_close - prev_adj_close', 'prev_adj_close') }} as return_1d,
    provider
from p
