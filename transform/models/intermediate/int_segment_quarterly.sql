{#
  Quarterly segment revenue with lineage.

  Each candidate quarter value is tied to the filing(s) it came from (its
  "basis"): a directly reported 3-month value to its filing, a derived value
  (YTD minus the previous YTD, e.g. Q4 = FY - 9M) to the PAIR of filings.
  A derived pair is only formed when the earlier filing was filed within
  200 days before the later one, i.e. both are from the same reporting year
  and so on the same segment definitions.

  - revenue: the value from the most recent basis (latest definitions).
  - revenue_yoy: growth between this quarter and the same quarter a year
    earlier taken from ONE basis (the latest filing that reports both), so
    growth never crosses a re-segmentation.
  - first_reported_value / is_restated: what the company originally said,
    and whether a later filing changed it by more than 0.5%.
#}
with f as (
    select * from {{ ref('int_segment_facts_all') }} where start_date is not null
),
direct as (
    select ticker, axis, axis_kind, member, member_name, concept, priority,
           start_date, end_date, value, filed as basis_filed, accn as basis, accn,
           'reported' as derivation
    from f
    where {{ days_between('start_date', 'end_date') }} between 80 and 100
),
pairs as (
    select a.ticker, a.axis, a.axis_kind, a.member, a.member_name, a.concept, a.priority,
           {{ add_days('b.end_date', 1) }} as start_date, a.end_date,
           a.value - b.value as value,
           a.filed as basis_filed, a.accn || '|' || b.accn as basis, a.accn,
           'ytd_difference' as derivation,
           row_number() over (
               partition by a.ticker, a.axis, a.member, a.concept, a.start_date, a.end_date, a.accn
               order by b.filed desc, b.accn desc
           ) as brn
    from f a
    join f b
      on a.ticker = b.ticker and a.axis = b.axis and a.member is not distinct from b.member
     and a.concept = b.concept
     and a.start_date = b.start_date
     and {{ days_between('b.end_date', 'a.end_date') }} between 80 and 100
     and b.filed <= a.filed
     and {{ days_between('b.filed', 'a.filed') }} <= 200
    where {{ days_between('a.start_date', 'a.end_date') }} > 100
),
cand as (
    select ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date,
           value, basis_filed, basis, accn, derivation
    from direct
    union all
    select ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date,
           value, basis_filed, basis, accn, derivation
    from pairs where brn = 1
),
-- one value per quarter per basis (best concept, reported before derived)
per_basis as (
    select * from (
        select cand.*,
               {{ calendar_quarter('end_date') }} as cq,
               row_number() over (
                   partition by ticker, axis, member, end_date, basis
                   order by case when derivation = 'reported' then 0 else 1 end, priority
               ) as rn
        from cand
    ) x where rn = 1
),
ranked as (
    select per_basis.*,
           row_number() over (
               partition by ticker, axis, member, end_date
               order by basis_filed desc, case when derivation = 'reported' then 0 else 1 end, priority, basis desc
           ) as latest_rn,
           first_value(value) over (
               partition by ticker, axis, member, end_date
               order by basis_filed, case when derivation = 'reported' then 0 else 1 end, priority, basis
           ) as first_reported_value
    from per_basis
),
yoy as (
    -- same basis, same member, a year apart; take the latest basis that has both
    select * from (
        select c.ticker, c.axis, c.member, c.end_date,
               {{ safe_div('c.value - p.value', 'p.value') }} as revenue_yoy,
               c.basis as yoy_basis,
               row_number() over (
                   partition by c.ticker, c.axis, c.member, c.end_date
                   order by case when c.derivation = 'reported' and p.derivation = 'reported' then 0 else 1 end,
                            c.basis_filed desc, c.basis desc
               ) as rn
        from per_basis c
        join per_basis p
          on p.ticker = c.ticker and p.axis = c.axis and p.member is not distinct from c.member
         and p.basis = c.basis
         and p.cq = {{ add_months('c.cq', -12) }}
         and p.value > 0
    ) x where rn = 1
),
latest as (
    select r.*,
           abs(r.value - r.first_reported_value) > 0.005 * abs(r.first_reported_value) as is_restated
    from ranked r
    where r.latest_rn = 1
),
joined as (
select l.ticker, l.axis, l.axis_kind, l.member, l.member_name, l.concept,
       l.start_date, l.end_date, l.value, l.basis_filed as filed, l.accn, l.basis, l.derivation,
       -- same-basis growth; if no single filing holds both quarters, fall back
       -- to the two latest values only when neither was ever restated
       coalesce(y.revenue_yoy,
                case when not l.is_restated and not lp.is_restated and lp.value > 0
                     then {{ safe_div('l.value - lp.value', 'lp.value') }} end) as revenue_yoy,
       case when y.revenue_yoy is not null then y.yoy_basis
            when lp.value is not null and not l.is_restated and not lp.is_restated then 'unrestated_values'
       end as yoy_basis,
       l.first_reported_value,
       l.is_restated,
       lp.end_date as lp_end_date
from latest l
left join yoy y
       on y.ticker = l.ticker and y.axis = l.axis and y.member is not distinct from l.member
      and y.end_date = l.end_date
left join latest lp
       on lp.ticker = l.ticker and lp.axis = l.axis and lp.member is not distinct from l.member
      and lp.cq = {{ add_months('l.cq', -12) }}
),
-- two period ends can fall in the same calendar quarter (52/53-week years), so
-- the year-ago join can match twice: keep one row per member and quarter end
deduped as (
    select j.*,
           row_number() over (partition by j.ticker, j.axis, j.member, j.end_date
                              order by j.lp_end_date desc nulls last) as dup_rn
    from joined j
)
select ticker, axis, axis_kind, member, member_name, concept, start_date, end_date, value, filed, accn, basis,
       derivation, revenue_yoy, yoy_basis, first_reported_value, is_restated
from deduped
where dup_rn = 1
