select
    ticker,
    cast(cik as bigint) as cik,
    name,
    role,
    cast(fiscal_year_end_month as integer) as fiscal_year_end_month
from {{ ref('companies') }}
