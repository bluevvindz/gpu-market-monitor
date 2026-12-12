-- Audit 14: names that differ only by (TM)/(R) marks or spacing must get the same class,
-- and Intel names other than Arc A/B/Pro cards are never counted as graphics cards.
with n as (
    select gpu_model, vendor, is_integrated, is_ambiguous,
           trim(regexp_replace(regexp_replace(lower(gpu_model), '\(tm\)|\(r\)|™|®', '', 'g'), '\s+', ' ', 'g')) as norm
    from {{ ref('int_gpu_models') }}
)
select a.gpu_model, b.gpu_model as other, 'same name, different class' as problem
from n a join n b on a.norm = b.norm and a.gpu_model < b.gpu_model
where a.vendor <> b.vendor or a.is_integrated <> b.is_integrated or a.is_ambiguous <> b.is_ambiguous
union all
select gpu_model, null, 'Intel name counted as a card'
from n
where vendor = 'Intel' and not is_integrated and not is_ambiguous
  and not (norm like 'intel arc a%' or norm like 'intel arc b%' or norm like '%arc pro%')
