# Verification: checking the data against the world

dbt tests check that the data agrees with itself. `gmm/verify.py` runs after
dbt on every pipeline run and checks the data against what the companies,
Valve and BLS actually published. It was added after a 2026-12-02 audit found
published numbers that passed every dbt test but were wrong (Intel segment
history stitched across a re-segmentation, a Steam share shown on one basis
with its change on another, NVIDIA results announced but not yet ingested).

| Check | What it does |
| --- | --- |
| Golden figures | `config/golden_figures.csv`: figures verified by hand against a filing, release or page (with its URL). The data must reproduce each within its tolerance. |
| Reconciliation | NVIDIA, AMD and Intel segments must add up to reported revenue for the last 8 quarters (Intel: Intel Products + All other, since its segments include intersegment foundry sales). |
| Plausibility | Segment growth outside -60%..+300% in the latest two quarters must be confirmed by a golden figure or the earnings release. |
| Basis | Every published change is recomputed from the value next to it, so a value and its change can never be on different bases. |
| Freshness | A 10-Q/10-K on EDGAR for a period the data lacks, filed over a day ago, raises a warning. An earnings release whose 10-Q isn't filed yet is listed under `pending_results`. |
| Earnings release | Headline revenue (and data-center revenue) parsed from each company's latest 8-K exhibit 99.1 with fixed per-company patterns (no LLM) must match the data. If a release can't be parsed, that is a warning, not a pass. |

Results go to `public/v1/verification.json`. A failing check **holds its
section** (revenue, capex, share, prices): export leaves that section's files,
facts and headline entries at their last verified version, the site shows
"Held for verification", the briefing isn't drafted, and the run opens a
pipeline-alert issue listing the failing figures. Other sections keep updating.

Two modelling rules back this up:

- Segment growth (`revenue_yoy`) is computed between two values from the same
  filing(s), so it never compares two segment definitions. Q4 values derived as
  full year minus nine months only pair filings from the same reporting year.
  `first_reported_value` / `is_restated` show when a later filing changed a value.
- Steam months where Valve's sample swung and reverted are flagged
  (`is_survey_anomaly`); changes into or out of them are left null.

## Keeping the golden set current

After each earnings season, add the new quarter's headline revenue and segment
figures for NVIDIA, AMD and Intel from their releases (copy the URL into
`source_url`; set the tolerance to half the release's rounding unit). A golden
figure is never edited to make a failing check pass; if the company restated,
add the restated figure with the new filing's URL and say so in `note`.
