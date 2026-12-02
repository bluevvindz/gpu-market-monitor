# GPU Market Monitor: data platform

An unattended pipeline that tracks the PC and AI chip market (NVIDIA, AMD,
Intel) and the hyperscaler spending that drives it. It runs every 3 hours on
GitHub Actions, so nothing depends on a PC being switched on. It ingests public
sources, models them with dbt, tests them, and publishes a static, versioned
data API that the website, the forecasts and the AI briefing all read.

```
 SEC EDGAR companyfacts ─┐
 SEC XBRL instances ─────┤ (segment & geography revenue)
 Yahoo / Stooq prices ───┤
 BLS CPI + PPI ──────────┼─► gmm ingest ─► raw Parquet ─► gmm load ─► dbt build ──► gate ──► public/v1
 Steam HW survey (+ Wayback backfill)        (data branch)   (DuckDB or   (models +    │      JSON / CSV / Parquet
 Steam player counts ────┤                                    Neon)        43 tests)   │      facts.json, status.json
 Keepa (paid, off) ──────┘                                                             └─► alerts (issue, webhook,
                                                                                            Healthchecks)
```

## Design choices worth knowing

* **Cadence-aware, failure-isolated ingestion.** One schedule; each source
  declares its own cadence and staleness limit in `config/sources.yml`. A source
  failing never stops the others, and its last good data stays in use.
* **A publish gate.** If any error-severity dbt test fails, nothing is exported.
  The site keeps the last good data, and `status.json` says why. `tests/test_pipeline_offline.py`
  proves this by corrupting the survey and asserting the publish is blocked.
* **Raw schema contract.** `gmm/load.py` declares every raw table's columns and
  types. Tables exist even before a source first succeeds (Keepa), so dbt never
  breaks on a missing file, and type drift fails loudly at load.
* **Quarterly numbers done properly.** 10-Qs report cash-flow items like capex
  only year to date, and 10-Ks report only full years. The `quarterize` macro
  derives every quarter as either reported or YTD(n) − YTD(n−1). A test then
  checks that the quarters add back to the reported fiscal year. NVIDIA's
  52/53-week fiscal calendar maps onto calendar quarters.
* **Segment revenue from XBRL.** SEC companyfacts drops dimensional facts, so
  Data Center vs Gaming, AWS and Azure come from parsing each filing's XBRL
  instance document. A reconciliation test checks segments against totals.
* **Survey revisions are tracked.** Each month appears in about 5 survey snapshots.
  We keep every snapshot, publish the latest, and flag months Valve revised.
* **Portable SQL.** The same dbt project runs on DuckDB (local, CI, fallback)
  and Postgres/Neon (production). CI runs the whole pipeline offline on both.
* **Grounding for the AI briefing.** `facts.json` holds every citable headline
  number with a stable `fact_id`. The briefing has to cite one for each number it writes.

## Outputs (`data` branch → `public/v1/`)

| File | What |
|---|---|
| `manifest.json` | Dataset list, row counts, last data date, sources |
| `gpu_vendor_share_monthly` | NVIDIA / AMD / Intel share of Steam users, raw and renormalised, MoM / YoY |
| `gpu_model_share_monthly` | Share by GPU model, laptop / integrated flags, revision ranges |
| `cpu_vendor_share_monthly` | Intel vs AMD CPU share |
| `company_quarterly` | Revenue, margins, R&D, capex, inventory, YoY / QoQ / TTM, fiscal and calendar labels |
| `segment_revenue_quarterly` | Revenue by segment and market platform, mapped to stable names |
| `geographic_revenue_quarterly` | Revenue by reported geography |
| `hyperscaler_capex_quarterly` | MSFT, GOOGL, AMZN and META capex plus TOTAL, YoY, TTM (the forecast driver) |
| `price_indexes_monthly` | CPI computers / IT and PPI semiconductors, with YoY and real YoY |
| `stock_prices_daily` | Daily closes for the 7 companies plus SOXX and SPY |
| `game_player_counts_daily` | Concurrent players for 12 top Steam games |
| `gpu_prices_daily` | Amazon GPU prices (only when Keepa is on) |
| `facts.json`, `headline.json`, `status.json` | Citable facts, home-page numbers, data health |

Each dataset ships as `.json` (`{meta, data}` with source, notes and freshness), `.csv` and `.parquet`.

## Run it locally

```bash
pip install -r requirements.txt
python -m gmm run --offline --force     # whole pipeline on fixtures, no network
python -m gmm run --force               # real sources (set SEC_USER_AGENT first)
python -m gmm ingest --only steam_survey --force
pytest -q
```

DuckDB lands at `warehouse/gmm.duckdb` (schemas `raw`, `staging`, `intermediate`, `marts`).
Setting `NEON_DATABASE_URL` switches loading and dbt to Postgres.

Setup, secrets and operations: [docs/SETUP.md](docs/SETUP.md).
