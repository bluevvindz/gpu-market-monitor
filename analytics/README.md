# analytics

Downstream of the dbt marts. Reads `marts.*` and writes the site JSON to `$GMM_DATA_DIR/public/v1/analytics/` (default `data/`).

    pip install -r analytics/requirements.txt
    python -m analytics.run            # live warehouse (Neon if NEON_DATABASE_URL, else $GMM_WAREHOUSE, default warehouse/gmm.duckdb)
    python -m analytics.run --sample   # synthetic dev warehouse, output flagged sample
    python -m pytest analytics/tests

Modules: `prices` (buy-or-wait signal), `squeeze` (AI squeeze index), `elasticity` (AMD share vs relative price).
MSRPs live in `seeds/gpu_msrp.csv` (one row per model, with a source URL).
