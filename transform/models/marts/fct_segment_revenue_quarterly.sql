-- Revenue by reportable segment / product line, mapped to stable names.
with q as (
    select * from {{ ref('int_segment_quarterly') }}
    where axis_kind in ('segment', 'product')
),
matched as (
    select
        q.*,
        r.segment,
        r.segment_group,
        row_number() over (
            partition by q.ticker, q.axis, q.member, q.end_date
            order by length(r.member_pattern) desc
        ) as rn
    from q
    left join {{ ref('segment_rules') }} r
           on r.ticker = q.ticker and lower(q.member_name) like lower(r.member_pattern)
),
mapped as (
    select
        ticker,
        axis,
        axis_kind,
        member_name as segment_raw,
        coalesce(segment, member_name) as segment,
        coalesce(segment_group, 'unmapped') as segment_group,
        start_date as period_start,
        end_date as period_end,
        {{ calendar_quarter('end_date') }} as calendar_quarter,
        value as revenue,
        derivation,
        accn
    from matched
    where rn = 1
),
-- A renamed member (Intel ClientComputingGroupMember -> ...AndPhysicalAIGroupMember,
-- Google ...SegmentMember) maps to the same segment and can appear twice for
-- one quarter. Keep the most recent filing's value so sums don't double count.
deduped as (
    select * from (
        select
            mapped.*,
            row_number() over (
                partition by ticker, axis, segment, period_end
                order by accn desc, segment_raw
            ) as dup_rn
        from mapped
    ) x
    where dup_rn = 1
)
select
    m.ticker, m.axis, m.axis_kind, m.segment_raw, m.segment, m.segment_group,
    m.period_start, m.period_end, m.calendar_quarter, m.revenue, m.derivation, m.accn,
    {{ safe_div('m.revenue - p.revenue', 'p.revenue') }} as revenue_yoy,
    {{ safe_div('m.revenue', 'c.revenue') }} as share_of_company_revenue
from deduped m
left join deduped p
       on p.ticker = m.ticker and p.axis = m.axis and p.segment = m.segment
      and p.calendar_quarter = {{ add_months('m.calendar_quarter', -12) }}
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = m.ticker and c.period_end = m.period_end
