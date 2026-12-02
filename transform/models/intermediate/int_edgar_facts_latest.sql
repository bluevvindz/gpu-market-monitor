-- One value per company x concept x period: the most recently filed figure
-- (so restatements win). Raw keeps every vintage for as-first-reported work.
--
-- Except a comparative figure a filing tagged with the wrong year: Amazon's
-- FY2012 10-K reported its 2012 quarters a second time under 2011 dates, so
-- "latest wins" replaced 2011's $9.857B first quarter with 2012's $13.185B.
-- The signature: the same filing states the identical value for the period one
-- year later. A real figure repeating to the dollar a year apart is not
-- plausible, so such a fact is dropped and the period keeps its other vintages.
with facts as (
    select * from {{ ref('stg_edgar_facts') }}
    where unit = 'USD'
),
mistagged as (
    select distinct a.accn, a.concept, a.start_date, a.end_date
    from facts a
    join facts b
      on b.accn = a.accn
     and b.concept = a.concept
     and b.value = a.value
     and {{ days_between('a.end_date', 'b.end_date') }} between 360 and 371
     and (a.start_date is null) = (b.start_date is null)
     and (a.start_date is null or {{ days_between('a.start_date', 'b.start_date') }} between 360 and 371)
    where a.value <> 0
),
ranked as (
    select
        f.*,
        row_number() over (
            partition by f.ticker, f.concept, f.unit, f.start_date, f.end_date
            order by f.filed desc, f.accn desc
        ) as rn
    from facts f
    left join mistagged m
      on m.accn = f.accn and m.concept = f.concept and m.end_date = f.end_date
     and m.start_date is not distinct from f.start_date
    where m.accn is null
)
select ticker, concept, metric, priority, unit, start_date, end_date, period_days, value, form, filed, accn
from ranked
where rn = 1
