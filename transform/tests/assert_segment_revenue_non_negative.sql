-- A negative reportable-segment quarter means a filing's tagging disagrees with
-- the rest of the year (seen with AMD's mistagged 10-Q members). Fix it in
-- seeds/segment_member_corrections.csv after checking the filing with
-- scripts/inspect_xbrl.py (diagnostics workflow).
select ticker, segment, period_end, revenue
from {{ ref('fct_segment_revenue_quarterly') }}
where axis_kind = 'segment' and revenue < 0
