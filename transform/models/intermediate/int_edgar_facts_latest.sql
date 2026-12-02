-- One value per company x concept x period: the most recently filed figure
-- (so restatements win). Raw keeps every vintage for as-first-reported work.
with ranked as (
    select
        *,
        row_number() over (
            partition by ticker, concept, unit, start_date, end_date
            order by filed desc, accn desc
        ) as rn
    from {{ ref('stg_edgar_facts') }}
    where unit = 'USD'
)
select ticker, concept, metric, priority, unit, start_date, end_date, period_days, value, form, filed, accn
from ranked
where rn = 1
