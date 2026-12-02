select
    series_id,
    cast(month as date) as month,
    value as index_value,
    footnotes
from {{ source('raw', 'bls_series') }}
where value is not null
