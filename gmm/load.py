"""Load raw Parquet into the warehouse `raw` schema (DuckDB or Postgres/Neon).

RAW_SCHEMAS is the contract between ingestion and dbt: every raw table
always exists with these columns and types, even before its source has
ever succeeded (e.g. Keepa while disabled), so dbt never breaks on a
missing file and type drift in a source shows up as a load error here.
"""
from __future__ import annotations

import io
import os
from pathlib import Path

import pandas as pd

from gmm.core import REPO_ROOT, log, table_root

T, D, INT, DATE, TS = "text", "double", "bigint", "date", "timestamptz"

RAW_SCHEMAS: dict[str, dict[str, str]] = {
    "edgar_facts": {"ticker": T, "cik": INT, "taxonomy": T, "concept": T, "metric": T, "priority": INT,
                    "unit": T, "start_date": DATE, "end_date": DATE, "value": D, "fy": INT, "fp": T,
                    "form": T, "filed": DATE, "accn": T, "frame": T, "fetched_at": TS},
    "edgar_segments": {"ticker": T, "cik": INT, "accn": T, "form": T, "filed": DATE, "report_date": DATE,
                       "concept": T, "start_date": DATE, "end_date": DATE, "axis": T, "member": T,
                       "value": D, "unit": T, "fetched_at": TS},
    "prices_daily": {"ticker": T, "date": DATE, "open": D, "high": D, "low": D, "close": D,
                     "adj_close": D, "volume": D, "provider": T, "fetched_at": TS},
    "bls_series": {"series_id": T, "year": INT, "period": T, "month": DATE, "value": D,
                   "footnotes": T, "fetched_at": TS},
    "steam_survey": {"snapshot_id": T, "snapshot_at": TS, "origin": T, "page": T, "section": T,
                     "item": T, "vendor_hint": T, "month": DATE, "pct": D, "fetched_at": TS},
    "steam_players": {"sampled_at": TS, "appid": INT, "game": T, "player_count": INT},
    "pipeline_state": {"source": T, "enabled": T, "critical": T, "status": T, "last_attempt_at": TS,
                       "last_success_at": TS, "last_data_date": DATE, "rows": INT, "consecutive_failures": INT,
                       "stale_after_hours": D, "is_stale": T, "last_error": T},
    "tsmc_revenue": {"month": DATE, "revenue_ntd_m": D, "basis": T, "accn": T, "filed": DATE, "fetched_at": TS},
    "corporate_events": {"ticker": T, "cik": INT, "accn": T, "form": T, "filed": DATE, "report_date": DATE,
                         "items": T, "url": T, "fetched_at": T},
    "earnings_releases": {"ticker": T, "accn": T, "filed": DATE, "report_date": DATE, "url": T, "title": T,
                          "text": T, "chars": INT, "fetched_at": TS, "revenue_usd": D, "period_end": DATE,
                          "guide_low_usd": D, "guide_high_usd": D, "parse_note": T, "parser_version": INT},
    "census_trade": {"hs_code": T, "month": DATE, "cty_code": T, "cty_name": T, "general_value_usd": D,
                     "consumption_value_usd": D, "quantity": D, "quantity_unit": T, "fetched_at": TS},
    "micron_dram_asp": {"fiscal_year": INT, "fiscal_quarter": INT, "compare_fy": INT, "compare_fq": INT, "basis": T,
                        "dram_sales_change_pct": D, "asp_low": D, "asp_high": D, "asp_phrase": T, "sentence": T,
                        "accn": T, "form": T, "filed": DATE, "report_date": DATE, "url": T, "parser_version": INT,
                        "fetched_at": TS},
    "nvda_customers": {"accn": T, "form": T, "filed": DATE, "report_date": DATE, "period_start": DATE, "period_end": DATE,
                       "period_kind": T, "own_period": INT, "member": T, "share_pct": D, "segment": T, "url": T,
                       "parser_version": INT, "fetched_at": TS},
    "keepa_prices": {"asin": T, "gpu_model": T, "variant": T, "vendor": T, "board_partner": T, "title": T,
                     "series": T, "observed_at": TS, "price_usd": D, "fetched_at": TS},
}

DUCK_TYPES = {T: "VARCHAR", D: "DOUBLE", INT: "BIGINT", DATE: "DATE", TS: "TIMESTAMPTZ"}
PG_TYPES = {T: "text", D: "double precision", INT: "bigint", DATE: "date", TS: "timestamptz"}


def target() -> str:
    return "neon" if os.environ.get("NEON_DATABASE_URL") else "duckdb"


def warehouse_path() -> Path:
    p = Path(os.environ.get("GMM_WAREHOUSE", REPO_ROOT / "warehouse" / "gmm.duckdb"))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def read_state_table() -> pd.DataFrame:
    from gmm.core import State, load_sources_config

    st, cfg = State(), load_sources_config()
    rows = []
    for name, c in cfg.items():
        s = st.source(name)
        h = st.hours_since_success(name)
        stale_after = float(c.get("stale_after_hours") or 0)
        rows.append({"source": name, "enabled": str(bool(c.get("enabled"))).lower(),
                     "critical": str(bool(c.get("critical"))).lower(), "status": s.get("status", "never_run"),
                     "last_attempt_at": s.get("last_attempt_at"), "last_success_at": s.get("last_success_at"),
                     "last_data_date": s.get("last_data_date"), "rows": s.get("rows"),
                     "consecutive_failures": s.get("consecutive_failures", 0),
                     "stale_after_hours": stale_after,
                     "is_stale": str(bool(c.get("enabled")) and stale_after > 0 and (h is None or h > stale_after)).lower(),
                     "last_error": s.get("last_error")})
    return pd.DataFrame(rows, columns=list(RAW_SCHEMAS["pipeline_state"]))


def read_raw(table: str) -> pd.DataFrame:
    cols = RAW_SCHEMAS[table]
    if table == "pipeline_state":
        return coerce(read_state_table(), cols)
    files = sorted(table_root(table).glob("*.parquet"))
    frames = [pd.read_parquet(f) for f in files]
    frames = [f for f in frames if not f.empty]
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=list(cols))
    for c in cols:
        if c not in df.columns:
            df[c] = None
    return coerce(df[list(cols)], cols)


def coerce(df: pd.DataFrame, cols: dict[str, str]) -> pd.DataFrame:
    """Normalise dtypes to the contract (e.g. ints that pandas made float because of NaN)."""
    df = df.copy()
    for c, t in cols.items():
        if t == INT:
            df[c] = pd.to_numeric(df[c], errors="coerce").round().astype("Int64")
        elif t == D:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        elif t == DATE:
            df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
        elif t == TS:
            df[c] = pd.to_datetime(df[c], errors="coerce", utc=True, format="ISO8601")
        else:
            df[c] = df[c].astype("string")
    return df


def load_duckdb() -> dict[str, int]:
    import duckdb

    con = duckdb.connect(str(warehouse_path()))
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    counts = {}
    for table, cols in RAW_SCHEMAS.items():
        df = read_raw(table)
        select = ", ".join(f'TRY_CAST("{c}" AS {DUCK_TYPES[t]}) AS "{c}"' for c, t in cols.items())
        con.register("src_df", df)
        con.execute(f"CREATE OR REPLACE TABLE raw.{table} AS SELECT {select} FROM src_df")
        con.unregister("src_df")
        counts[table] = len(df)
    con.close()
    return counts


def load_postgres() -> dict[str, int]:
    import psycopg2

    conn = psycopg2.connect(os.environ["NEON_DATABASE_URL"])
    counts = {}
    with conn:
        with conn.cursor() as cur:
            cur.execute("CREATE SCHEMA IF NOT EXISTS raw")
            for table, cols in RAW_SCHEMAS.items():
                df = read_raw(table)
                ddl = ", ".join(f'"{c}" {PG_TYPES[t]}' for c, t in cols.items())
                # load into a staging table, then swap, so readers never see a half-loaded table
                cur.execute(f"DROP TABLE IF EXISTS raw.{table}__load")
                cur.execute(f"CREATE TABLE raw.{table}__load ({ddl})")
                buf = io.StringIO()
                df.to_csv(buf, index=False, header=False, na_rep="\\N")
                buf.seek(0)
                cur.copy_expert(f"COPY raw.{table}__load FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)
                cur.execute(f"DROP TABLE IF EXISTS raw.{table} CASCADE")
                cur.execute(f"ALTER TABLE raw.{table}__load RENAME TO {table}")
                counts[table] = len(df)
    conn.close()
    return counts


def load() -> dict[str, int]:
    counts = load_postgres() if target() == "neon" else load_duckdb()
    log.info("loaded raw tables into %s: %s", target(), counts)
    return counts
