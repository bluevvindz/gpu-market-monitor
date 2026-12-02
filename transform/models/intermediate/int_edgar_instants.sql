-- Point-in-time balance-sheet values (inventory, cash) at each period end.
with ranked as (
    select
        ticker, metric, end_date, value, filed, accn,
        row_number() over (partition by ticker, metric, end_date order by priority, filed desc) as rn
    from {{ ref('int_edgar_facts_latest') }}
    where start_date is null
)
select ticker, metric, end_date, value, filed, accn
from ranked
where rn = 1
