{# Small helpers so the same SQL runs on DuckDB (local/CI) and Postgres (Neon). #}

{% macro days_between(start_col, end_col) -%}
    (cast({{ end_col }} as date) - cast({{ start_col }} as date))
{%- endmacro %}

{% macro add_days(date_col, n) -%}
    cast(cast({{ date_col }} as date) + ({{ n }}) * interval '1 day' as date)
{%- endmacro %}

{% macro add_months(date_col, n) -%}
    cast(cast({{ date_col }} as date) + ({{ n }}) * interval '1 month' as date)
{%- endmacro %}

{% macro trunc_to(part, date_col) -%}
    cast(date_trunc('{{ part }}', cast({{ date_col }} as date)) as date)
{%- endmacro %}

{% macro safe_div(num, den) -%}
    (cast({{ num }} as double precision) / nullif(cast({{ den }} as double precision), 0))
{%- endmacro %}

{# Calendar quarter a fiscal period belongs to: the quarter containing the
   period's midpoint-ish (end date minus 45 days). Handles 52/53-week years. #}
{% macro calendar_quarter(end_col) -%}
    {{ trunc_to('quarter', add_days(end_col, -45)) }}
{%- endmacro %}

{# Nearest month-end to a period end date (NVIDIA's "Jan 26" -> Jan 31). #}
{% macro nearest_month_end(end_col) -%}
    {{ add_days(trunc_to('month', add_days(end_col, 15)), -1) }}
{%- endmacro %}

{% macro median_of(col) -%}
    {%- if target.type == 'duckdb' -%} median({{ col }})
    {%- else -%} percentile_cont(0.5) within group (order by {{ col }})
    {%- endif -%}
{%- endmacro %}
