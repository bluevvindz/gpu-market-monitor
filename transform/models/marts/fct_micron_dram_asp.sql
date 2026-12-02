-- Micron's DRAM average selling price change, as Micron states it in each 10-Q/10-K.
-- One row per (period, comparison period, basis); the latest filing that states it wins.
-- Public: SEC filings may be quoted with a citation, and every row carries its sentence and URL.
with r as (
    select *,
           row_number() over (partition by fiscal_year, fiscal_quarter, compare_fy, compare_fq
                              order by filed desc, accn desc) as rn
    from {{ source('raw', 'micron_dram_asp') }}
    where asp_low is not null
)
select fiscal_year, fiscal_quarter, compare_fy, compare_fq, basis,
       dram_sales_change_pct, asp_low, asp_high, (asp_low + asp_high) / 2.0 as asp_mid,
       asp_phrase, sentence, form, filed, accn, url
from r
where rn = 1
