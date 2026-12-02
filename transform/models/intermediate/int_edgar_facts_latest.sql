-- One value per company x concept x period: the most recently filed figure
-- (so restatements win). Raw keeps every vintage for as-first-reported work.
--
-- Except a comparative figure a filing tagged with the wrong year. Amazon's
-- FY2012 10-K swapped its 2012 and 2011 quarterly revenue dates, so "latest
-- wins" showed 2012's $13.185B as Q1 2011 (the 10-Q says $9.857B). Such a fact
-- is dropped when (1) other filings report exactly that value for the period one
-- year earlier or later, and (2) no other filing reports that value for this
-- period. A genuine figure that happens to repeat a year apart still passes (2),
-- because its own 10-Q or 10-K reports it too.
with facts as (
    select * from {{ ref('stg_edgar_facts') }}
    where unit = 'USD'
),
mistagged as (
    select distinct a.accn, a.concept, a.start_date, a.end_date
    from facts a
    join facts b
      on b.ticker = a.ticker
     and b.concept = a.concept
     and b.accn <> a.accn
     and b.value = a.value
     and abs({{ days_between('a.end_date', 'b.end_date') }}) between 360 and 371
     and (a.start_date is null) = (b.start_date is null)
     and (a.start_date is null or abs({{ days_between('a.start_date', 'b.start_date') }}) between 360 and 371)
    where a.value <> 0
      and not exists (
          select 1 from facts c
          where c.ticker = a.ticker and c.concept = a.concept and c.accn <> a.accn
            and c.end_date = a.end_date and c.start_date is not distinct from a.start_date
            and c.value = a.value
      )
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
