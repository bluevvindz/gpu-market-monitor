-- Calendar spine (portable recursive CTE; no generate_series dialect issues).
with recursive spine(d) as (
    select cast('2010-01-01' as date)
    union all
    select {{ add_days('d', 1) }} from spine where d < current_date
)
select
    d as date_day,
    {{ trunc_to('month', 'd') }} as month,
    {{ trunc_to('quarter', 'd') }} as quarter,
    cast(extract(year from d) as integer) as year
from spine
