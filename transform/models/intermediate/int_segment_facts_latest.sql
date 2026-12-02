with ranked as (
    select
        ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date, value, filed, accn,
        row_number() over (
            partition by ticker, axis, member, concept, start_date, end_date
            order by filed desc, accn desc
        ) as rn
    from {{ ref('stg_edgar_segments') }}
)
select ticker, axis, axis_kind, member, member_name, concept, priority, start_date, end_date, value, filed, accn
from ranked
where rn = 1
