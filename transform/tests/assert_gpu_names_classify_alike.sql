-- Audit 14: names that differ only by (TM)/(R) marks or spacing get the same class. The names are
-- normalised here with plain replace() calls, independently of the model's regex.
with n as (
    select gpu_model, vendor, is_integrated, is_ambiguous,
           replace(replace(replace(replace(replace(replace(lower(gpu_model), '(tm)', ''), '(r)', ''), '™', ''), '®', ''), ' ', ''), chr(9), '') as squashed
    from {{ ref('int_gpu_models') }}
)
select a.gpu_model, b.gpu_model as other, 'same name, different class' as problem
from n a join n b on a.squashed = b.squashed and a.gpu_model < b.gpu_model
where a.vendor <> b.vendor or a.is_integrated <> b.is_integrated or a.is_ambiguous <> b.is_ambiguous
union all
-- Intel's only cards are Arc A-/B-series and Arc Pro
select gpu_model, null, 'Intel name counted as a card'
from n
where vendor = 'Intel' and not is_integrated and not is_ambiguous
  and not (squashed like 'intelarca%' or squashed like 'intelarcb%' or squashed like '%arcpro%')
union all
-- known built-in graphics and ambiguous names from the audit
select gpu_model, null, 'known built-in or ambiguous name counted as a card'
from n
where not is_integrated and not is_ambiguous
  and squashed in ('amdradeongraphics', 'intelgraphics', 'intelarcgraphics', 'amdradeonhd7660g', 'atiradeonhd3200')
