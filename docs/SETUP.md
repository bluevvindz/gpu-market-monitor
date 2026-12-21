# Setup and operations

## Secrets (Settings → Secrets and variables → Actions)

| Secret | Required? | What it does |
|---|---|---|
| `SEC_USER_AGENT` | **Yes** | The SEC requires a contact in the User-Agent, e.g. `GPU Market Monitor your-email@example.com`. Without it EDGAR may block requests. |
| `BLS_API_KEY` | Recommended | Free from https://data.bls.gov/registrationEngine/. Without it the pipeline uses BLS API v1 (25 queries/day, 10-year windows). |
| `HEALTHCHECKS_PING_URL` | Recommended | Free check at healthchecks.io. Set period 1 day and grace 8h (the pipeline runs once a day). It emails you if a scheduled run never starts, which GitHub won't. |
| `NEON_DATABASE_URL` | Later | Neon connection string. When set, raw and marts load into Postgres instead of DuckDB. Power BI connects here. |
| `ALERT_WEBHOOK_URL` | Optional | Slack or Discord incoming webhook for alerts. |
| `KEEPA_API_KEY` | Later (paid) | Then set `keepa.enabled: true` in `config/sources.yml` and fill `transform/seeds/keepa_asins.csv`. |
| `ANTHROPIC_API_KEY` | Later | Used by the AI briefing (analytics/). |

## Alerts: what happens when something breaks

* **Run failed** (publish gate blocked, or a critical source failed): the job
  goes red, GitHub emails you, and a `pipeline-alert` issue opens.
* **Degraded** (a non-critical source failed, or any source went stale past its limit):
  a `pipeline-alert` issue opens. Issues only get a new comment when the set of
  problems changes, and they close automatically when a run comes back clean.
* **Run never started**: Healthchecks.io emails you.

## Operating

* Manual run: Actions → pipeline → Run workflow (`force` refreshes everything, `only` limits sources).
* The `data` branch holds raw Parquet, archived survey HTML, `state.json`,
  `run_log.jsonl` (last 2000 runs) and `public/v1/`. Each run force-pushes a single
  squashed commit, so the repo stays small. The files themselves are the audit trail.
* First run: the Wayback backfill pulls about 30 archived survey pages per run, so
  roughly 13 years of monthly history fills in over a day or two. EDGAR segment
  parsing works through about 60 filings per run.

## Known caveats

* Steam survey: opt-in, Steam users only, noisy month to month. Valve occasionally
  revises a month. We keep every snapshot and flag revisions.
* Hyperscaler capex = payments for property & equipment. It excludes finance
  leases, which are large for Microsoft.
* Yahoo Finance's chart endpoint is unofficial and its terms restrict
  redistribution. Before the site goes public, show derived metrics (indexed
  performance, returns) rather than republishing raw price files, or switch
  to a licensed feed.
* GitHub disables schedules in public repos after 60 days without activity.
  The data-branch pushes count as activity, and Healthchecks catches it if they don't.
