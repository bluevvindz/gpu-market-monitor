# analytics

Downstream of the dbt marts. Reads `marts.*` and writes the site JSON to `$GMM_DATA_DIR/public/v1/analytics/` (default `data/`).

    pip install -r analytics/requirements.txt
    python -m analytics.run            # live warehouse (Neon if NEON_DATABASE_URL, else $GMM_WAREHOUSE, default warehouse/gmm.duckdb)
    python -m analytics.run --sample   # synthetic dev warehouse, output flagged sample
    python -m pytest analytics/tests

Modules: `prices` (street price against MSRP and its own 12 months, with a listing-quality flag), `squeeze` (AI squeeze index).
Prices come from the pipeline's `fct_gpu_model_prices_daily` (per model and memory variant, already joined to the launch prices in `transform/seeds/gpu_catalog.csv`). Keepa's licence allows showing prices and statistics but not redistributing data, so price outputs are written only while `gmm.export.keepa_publishable()` is true and never per listing.

## Claude credentials for the briefing

The briefing drafts with Claude when a credential is available, and with the plain template when none is.
Either way the fact checker decides whether it publishes. `analytics/llm_auth.py` tries, in order:

1. **Keyless sign-in (Workload Identity Federation).** The pipeline job asks GitHub for a short-lived identity
   token and the Anthropic SDK exchanges it for a short-lived access token, so no key is stored anywhere.
   One-time setup in the Claude Console: Settings > Workload identity > Connect workload > GitHub Actions, with
   the rule's subject set to exactly `repo:<owner>/<repo>:ref:refs/heads/main` and audience
   `https://api.anthropic.com`. Then add these repository **variables** (they are ids, not secrets):
   `ANTHROPIC_FEDERATION_RULE_ID` (`fdrl_...`), `ANTHROPIC_ORGANIZATION_ID`, and optionally
   `ANTHROPIC_SERVICE_ACCOUNT_ID` (`svac_...`) and `ANTHROPIC_WORKSPACE_ID` (`wrkspc_...`, needed only when the
   rule covers more than one workspace). The job needs `id-token: write`, which `pipeline.yml` already grants.
   On a failed sign-in the run log prints the token's subject, and the Console's Workload identity > History tab
   shows why it was refused.
2. **`ANTHROPIC_API_KEY` repository secret.** Used when keyless is not set up, or if keyless fails.

`meta.json` records which one was used (`briefing.auth`) and the tokens and cost of the draft (`briefing.usage`).

## Forecast log

`state/analytics/forecast_log.csv` is append-only: the first forecast made from each origin quarter is kept and later
scored. What stops it being quietly rewritten:

- Each row carries `row_hash`, the SHA-256 of the previous row's hash and the row's own fields. Changing or removing an
  earlier row changes every hash after it.
- Every pipeline run prints the row count and head hash in its log on GitHub, which this code cannot edit, and checks the
  stored hashes first. A mismatch fails loudly.
- The log is published as `downloads/forecast_log.csv`, so anyone can keep a copy and compare heads later.

What it does not do: the data branch itself is rebuilt on every run, so the log is tamper-evident, not tamper-proof. An
externally timestamped copy (an append-only branch) is the next step.

Only forecasts made with the current method are scored (`status = published`). Entries from an earlier method stay in the
log as `superseded_method` and are listed separately.

One removal is on record. Forecasts logged before 2026-12-02 03:00 UTC (the first hours after launch) were made from
segment data that turned out to be mislabelled in the companies' own filings and in one mapping rule. None had come due.
They were removed and the forecasts re-made from corrected data. The scorecard file carries this under `voided`.

## Data checks

- `meta.json > data_checks.segments_exceed_company_revenue` lists quarters where a company's segments add up to more
  than its reported revenue, which means a subtotal or mislabelled segment got in. Segment forecasts for that company
  are skipped until it clears.
- When the briefing's draft uses a direction word that disagrees with a fact ("fell" next to a positive figure), the
  disagreement is written to `state/analytics/briefing_data_disputes.jsonl` and `meta.json > briefing.data_disputes`
  before the model is asked to correct the draft. The first time this happened the model was right and the data was wrong.
