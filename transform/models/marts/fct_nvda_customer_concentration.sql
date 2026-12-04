-- NVIDIA's direct customers at 10% or more of total revenue, per quarter and fiscal year.
-- One filing per period: the filing that first reported it as its own period; for periods only seen
-- as comparatives (before the earliest filing parsed), the latest filing that shows them.
-- member = '' marks a period whose own filing tagged no customer at 10% or more.
-- Public: SEC filings, with the filing link on every row.
with r as (
    select * from {{ source('raw', 'nvda_customers') }}
),
filings as (
    select period_start, period_end, accn, filed, max(own_period) as own
    from r
    group by period_start, period_end, accn, filed
),
pick as (
    select period_start, period_end, accn,
           row_number() over (partition by period_start, period_end
                              order by own desc,
                                       case when own = 1 then filed else date '9999-12-31' end asc,
                                       filed desc, accn desc) as rn
    from filings
)
select r.period_start, r.period_end, r.period_kind, r.member,
       r.share_pct, r.segment, r.own_period, r.form, r.filed, r.accn, r.url
from r
join pick p
  on p.period_start = r.period_start and p.period_end = r.period_end and p.accn = r.accn and p.rn = 1
-- a period with customers in its chosen filing never also shows the "none" row
where not (r.member = '' and exists (
    select 1 from r r2 where r2.accn = r.accn and r2.period_start = r.period_start
                         and r2.period_end = r.period_end and r2.member <> ''))
