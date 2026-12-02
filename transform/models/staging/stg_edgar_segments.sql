with src as (
    select
        ticker,
        accn,
        form,
        filed,
        concept,
        start_date,
        end_date,
        axis,
        member,
        value,
        unit,
        case concept
            when 'Revenues' then 1
            when 'RevenueFromContractWithCustomerExcludingAssessedTax' then 2
            when 'SalesRevenueNet' then 3
            else 4
        end as priority,
        case
            when axis is null then 'total'
            when axis like '%StatementBusinessSegmentsAxis' then 'segment'
            when axis like '%ProductOrServiceAxis' then 'product'
            when axis like '%StatementGeographicalAxis' then 'geography'
            else 'other'
        end as axis_kind
    from {{ source('raw', 'edgar_segments') }}
    where value is not null and unit = 'USD'
)
select
    *,
    case when member is null then null
         when strpos(member, ':') > 0 then substr(member, strpos(member, ':') + 1)
         else member end as member_name
from src
