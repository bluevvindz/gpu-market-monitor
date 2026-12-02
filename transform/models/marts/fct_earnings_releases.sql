-- Latest earnings press releases per company, for the briefing to quote.
select ticker, accn, filed, report_date, url, title, chars,
       row_number() over (partition by ticker order by filed desc) as recency_rank
from {{ source('raw', 'earnings_releases') }}
