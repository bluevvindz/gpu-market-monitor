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
        accn,
        basis,
        revenue_yoy,
        first_reported_value,
        is_restated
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
),
-- Segment shares are only meaningful when segments add up to the company:
-- Intel's segments include intersegment (foundry) sales that are eliminated
-- on consolidation, so their sum exceeds revenue. There, share is left null.
-- A renamed member keeps its growth on the filing that used the old name;
-- borrow it when the kept row has none.
yoy_any as (
    select ticker, axis, segment, period_end, revenue_yoy from (
        select mapped.*, row_number() over (
            partition by ticker, axis, segment, period_end order by accn desc) as rn
        from mapped where revenue_yoy is not null
    ) x where rn = 1
),
-- A value derived by differencing (e.g. Q4 = full year - 9 months) can be
-- garbage when the two filings define the segment differently even within one
-- reporting year. Such a value is held back (revenue null, raw kept in
-- revenue_unverified) when it is negative or more than 3x away from each of
-- its neighbouring quarters.
nb as (
    select d.ticker, d.axis, d.segment, d.period_end,
           lag(d.revenue) over w as prev_q,
           lead(d.revenue) over w as next_q,
           ya.revenue as year_ago
    from deduped d
    left join deduped ya
           on ya.ticker = d.ticker and ya.axis = d.axis and ya.segment = d.segment
          and ya.calendar_quarter = {{ add_months('d.calendar_quarter', -12) }}
    window w as (partition by d.ticker, d.axis, d.segment order by d.period_end)
),
seg_sum as (
    select ticker, period_end, sum(revenue) as seg_total
    from deduped
    where axis_kind = 'segment' and segment_group not in ('subtotal', 'legacy')
    group by ticker, period_end
)
select
    m.ticker, m.axis, m.axis_kind, m.segment_raw, m.segment, m.segment_group,
    m.period_start, m.period_end, m.calendar_quarter,
    case when q.implausible then null else m.revenue end as revenue,
    m.derivation, m.accn,
    -- growth between two values taken from the same filing(s), so it never
    -- compares two different segment definitions
    coalesce(m.revenue_yoy, ya.revenue_yoy) as revenue_yoy,
    case when ss.seg_total is null or ss.seg_total <= 1.02 * c.revenue
         then {{ safe_div('m.revenue', 'c.revenue') }} end as share_of_company_revenue,
    m.basis,
    m.first_reported_value,
    m.is_restated,
    m.revenue as revenue_unverified,
    case when q.implausible then 'derived value out of line with neighbouring quarters; held back' end as quality_flag
from deduped m
left join (
    select d.ticker, d.axis, d.segment, d.period_end,
           d.derivation = 'ytd_difference'
           and (d.revenue < 0
                -- out of line with every neighbour it has: a real step change (an acquisition, such as
                -- AMD's Embedded after Xilinx in Q1 2022) leaves it in line with the quarter on the other side
                or ((nb.prev_q > 0 and nb.next_q > 0
                     and (d.revenue > 3 * nb.prev_q or d.revenue < nb.prev_q / 3)
                     and (d.revenue > 3 * nb.next_q or d.revenue < nb.next_q / 3))
                    -- seasonal businesses (Reality Labs Q4) are fine if in line with a year ago
                    and (nb.year_ago is null or nb.year_ago <= 0
                         or d.revenue > 3 * nb.year_ago or d.revenue < nb.year_ago / 3))) as implausible
    from deduped d
    join nb on nb.ticker = d.ticker and nb.axis = d.axis and nb.segment = d.segment and nb.period_end = d.period_end
) q on q.ticker = m.ticker and q.axis = m.axis and q.segment = m.segment and q.period_end = m.period_end
left join {{ ref('fct_company_quarterly') }} c
       on c.ticker = m.ticker and c.period_end = m.period_end
left join yoy_any ya
       on ya.ticker = m.ticker and ya.axis = m.axis and ya.segment = m.segment and ya.period_end = m.period_end
left join seg_sum ss
       on ss.ticker = m.ticker and ss.period_end = m.period_end
