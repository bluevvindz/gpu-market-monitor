-- Filer tagging errors confirmed against the filing (see seed
-- segment_member_corrections and scripts/inspect_xbrl.py) are fixed here, and
-- member_as_filed keeps the original tag for audit.
with src as (
    select
        r.ticker,
        r.accn,
        form,
        filed,
        concept,
        start_date,
        end_date,
        axis,
        coalesce(c.member_corrected, r.member) as member,
        r.member as member_as_filed,
        c.member_corrected is not null as is_corrected,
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
    from {{ source('raw', 'edgar_segments') }} r
    left join {{ ref('segment_member_corrections') }} c
        on c.ticker = r.ticker and c.accn = r.accn and c.member_as_filed = r.member
    where value is not null and unit = 'USD'
)
select
    *,
    case when member is null then null
         when strpos(member, ':') > 0 then substr(member, strpos(member, ':') + 1)
         else member end as member_name
from src
