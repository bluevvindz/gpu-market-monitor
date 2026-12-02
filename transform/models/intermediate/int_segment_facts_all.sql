-- Every vintage of every segment fact: one row per filing (accn) per period.
-- int_segment_quarterly needs all vintages, not just the latest, because a
-- company that re-segments restates history in later filings. Mixing a value
-- from an old filing with one from a restated filing silently produces a
-- number on no definition at all (audit 2026-12-02: Intel Q4 2023 Client
-- came out as $11.9B instead of $8.8B that way).
-- Members are matched case-insensitively and take the latest spelling.
with canon as (
    select
        *,
        first_value(member) over (
            partition by ticker, axis, lower(member)
            order by filed desc, accn desc
        ) as member_canonical
    from {{ ref('stg_edgar_segments') }}
),
ranked as (
    select
        ticker, axis, axis_kind,
        member_canonical as member,
        case when member_canonical is null then null
             when strpos(member_canonical, ':') > 0
                 then substr(member_canonical, strpos(member_canonical, ':') + 1)
             else member_canonical end as member_name,
        concept, priority, start_date, end_date, value, filed, accn,
        row_number() over (
            partition by ticker, axis, lower(member), concept, start_date, end_date, accn
            order by value desc
        ) as rn
    from canon
)
select ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date, value, filed, accn
from ranked
where rn = 1
