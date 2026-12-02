# analytics

Downstream of the dbt marts. Reads `marts.*` and writes the site JSON to `$GMM_DATA_DIR/public/v1/analytics/` (default `data/`).

    pip install -r analytics/requirements.txt
    python -m analytics.run            # live warehouse (Neon if NEON_DATABASE_URL, else $GMM_WAREHOUSE, default warehouse/gmm.duckdb)
    python -m analytics.run --sample   # synthetic dev warehouse, output flagged sample
    python -m pytest analytics/tests

Modules: `prices` (buy-or-wait signal), `squeeze` (AI squeeze index), `elasticity` (AMD share vs relative price).
MSRPs live in `seeds/gpu_msrp.csv` (one row per model, with a source URL).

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
