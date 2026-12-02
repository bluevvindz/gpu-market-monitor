select
    ticker,
    cik,
    concept,
    metric,
    priority,
    unit,
    start_date,
    end_date,
    case when start_date is null then null else {{ days_between('start_date', 'end_date') }} end as period_days,
    value,
    form,
    filed,
    accn
from {{ source('raw', 'edgar_facts') }}
where value is not null
  and end_date is not null
