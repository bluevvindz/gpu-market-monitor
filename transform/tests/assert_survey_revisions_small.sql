-- The same month seen in several snapshots should agree. Large moves mean
-- Valve revised the data (worth a note on the site) or the month anchoring broke.
{{ config(severity='warn') }}
select section, item, month, revision_range_pp
from {{ ref('int_steam_survey_latest') }}
where revision_range_pp > 1.0
