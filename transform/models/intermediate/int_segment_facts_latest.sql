-- Latest value per fact. Filers sometimes change a member's capitalization
-- between forms (AMD: DataCenterMember in 10-Qs, DatacenterMember in 10-Ks),
-- which would split one series in two and break YTD differencing. So members
-- are matched case-insensitively and take the most recently filed spelling.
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
            partition by ticker, axis, lower(member), concept, start_date, end_date
            order by filed desc, accn desc
        ) as rn
    from canon
)
select ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date, value, filed, accn
from ranked
where rn = 1
