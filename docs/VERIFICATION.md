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


## The golden set grows by itself

`config/golden_figures.csv` is the hand-checked seed. Nobody needs to extend it
each quarter. Two kinds of figures are promoted automatically to
`public/v1/locked_figures.json` (on the data branch), and every later run must
reproduce them:

- **Release-confirmed:** a quarter's revenue, and the segment the release
  states, once the XBRL value and the 8-K earnings release agree.
- **Final at the source:** Steam survey months two or more months old
  (Valve never revises them), and BLS index months six or more months old.

Nothing is promoted from a section that failed a check in the same run. If a
locked figure changes, the section is held, unless a newer filing restated it.
In that case it warns, which opens an alert, and the restated value is locked.

What still needs a person: when a company changes its press-release wording,
the release parser can't find the headline figure. The run warns and opens an
alert issue. Update the pattern in `parse_release`. Hyperscaler capex has no
automatic second source. The seed rows guard its history, but new quarters
are checked only for internal consistency.

## Site tiles

Stat tiles get their numbers through `metric()` in `site/src/lib/guard.js`. It
reads the value and its change from the same row and fails the site build
when the change isn't registered as computed on that value. The last good
site then stays deployed. A tile in a held section is marked "Held for
verification". A tile on a flagged row (a Steam sampling swing, or a quality
flag) shows no comparison.
