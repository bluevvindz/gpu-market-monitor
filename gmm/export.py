"""Publish marts as a static, versioned data API under data/public/v1/.

Every dataset is written as JSON ({meta, data}), CSV and Parquet. The JSON
meta block carries source attribution, definitions and freshness, so the
site (and anyone downloading the files) can cite and caveat it correctly.

facts.json is a flat table of headline numbers with stable ids. The AI
briefing must cite a fact_id for every number it writes, and a checker
matches each claim against this table before anything is published.
"""
from __future__ import annotations

import json
import math
import os
from typing import Any

import pandas as pd

from gmm.core import log, private_dir, public_dir, utcnow
from gmm.licensing import hold_display_only, scrub_public
from gmm.load import target, warehouse_path

SCHEMA_VERSION = "1.0"

SEC = {"name": "SEC EDGAR (XBRL financial data)", "url": "https://www.sec.gov/edgar/sec-api-documentation"}
STEAM = {"name": "Steam Hardware & Software Survey (Valve)", "url": "https://store.steampowered.com/hwsurvey"}
BLS = {"name": "U.S. Bureau of Labor Statistics", "url": "https://www.bls.gov/developers/"}
PRICES = {"name": "Daily market prices (Yahoo Finance / Stooq)", "url": "https://finance.yahoo.com"}
STEAMAPI = {"name": "Steam Web API (concurrent players)", "url": "https://partner.steamgames.com/doc/webapi/ISteamUserStats"}
TSMC = {"name": "TSMC monthly revenue reports (SEC Form 6-K)",
        "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001046179&type=6-K"}
SEC8K = {"name": "Company earnings press releases (SEC Form 8-K, Exhibit 99.1)", "url": "https://www.sec.gov/edgar"}
SEC8K_ALL = {"name": "SEC EDGAR filing index (Form 8-K item codes)", "url": "https://www.sec.gov/edgar"}
CENSUS = {"name": "U.S. Census Bureau, international trade (imports by HS code)",
          "url": "https://www.census.gov/foreign-trade/data/index.html"}
MICRON = {"name": "Micron Technology 10-Q / 10-K filings (SEC EDGAR)",
          "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000723125&type=10-Q"}
NVDA10Q = {"name": "NVIDIA 10-Q / 10-K filings, XBRL (SEC EDGAR)",
           "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001045810&type=10-Q"}
KEEPA = {"name": "Keepa (Amazon price history)", "url": "https://keepa.com", "attribution": "Price data: Keepa"}

DATASETS: list[dict[str, Any]] = [
    {"name": "gpu_vendor_share_monthly", "table": "fct_gpu_share_monthly", "order": "month, vendor",
     "source": STEAM, "date_col": "month",
     "description": "GPU vendor share among Steam survey respondents.",
     "notes": ["share_pct is the share of ALL Steam GPUs (raw sum of listed models); share_of_identified_pct renormalises NVIDIA/AMD/Intel models to 100%.",
               "mom_change_pp / yoy_change_pp are on the share_pct basis; identified_* changes are on the share_of_identified_pct basis.",
               "is_survey_anomaly marks months where Valve's sample swung and reverted; changes involving those months are null.",
               "discrete_* changes are on the discrete_share_of_identified_pct basis. In May 2026 Valve split RX 9070 XT and RX 9060 XT out of 'AMD Radeon(TM) Graphics' (classed integrated); discrete changes spanning that month are like for like (discrete_yoy_basis = like_for_like): only cards listed under the same name in both months count, each month re-based on those cards' weight (discrete_yoy_common_models, discrete_yoy_common_weight_pct, discrete_yoy_common_weight_then_pct), so neither the relabel nor a newly listed card is counted as a market move. Names that can mean integrated graphics or a card (e.g. 'Intel Arc Graphics', 'Intel(R) Graphics') count as neither discrete nor integrated (listed_unknown_pct).",
               "The survey is opt-in and samples Steam users only; month-to-month noise of 1-2 points is normal."]},
    {"name": "gpu_model_share_monthly", "table": "fct_gpu_model_share_monthly", "order": "month, share_rank",
     "source": STEAM, "date_col": "month", "description": "Share of Steam users by GPU model."},
    {"name": "cpu_vendor_share_monthly", "table": "fct_cpu_vendor_share_monthly", "order": "month, vendor",
     "source": STEAM, "date_col": "month", "description": "CPU vendor share among Steam users (Windows)."},
    {"name": "company_quarterly", "table": "fct_company_quarterly", "order": "ticker, period_end",
     "source": SEC, "date_col": "period_end",
     "description": "Quarterly financials for NVIDIA, AMD, Intel and the four largest hyperscalers.",
     "notes": ["Quarters not reported directly are derived from year-to-date filings (revenue_derivation).",
               "calendar_quarter maps each fiscal quarter to the calendar quarter it mostly covers."]},
    {"name": "segment_revenue_quarterly", "table": "fct_segment_revenue_quarterly",
     "order": "ticker, period_end, segment", "source": SEC, "date_col": "period_end",
     "description": "Revenue by segment / market platform (e.g. Data Center, Gaming, AWS).",
     "notes": ["revenue is on the latest filing's segment definitions; first_reported_value is what the company originally reported and is_restated marks a later change.",
               "revenue_yoy compares two values from the same filing(s), so growth never spans a re-segmentation (basis/yoy_basis name the filings).",
               "share_of_company_revenue is null where segments include intersegment sales (Intel).",
               "quality_flag: derived values out of line with neighbouring quarters are held back (revenue null, revenue_unverified kept)."]},
    {"name": "geographic_revenue_quarterly", "table": "fct_geographic_revenue_quarterly",
     "order": "ticker, period_end, region_raw", "source": SEC, "date_col": "period_end",
     "description": "Revenue by reported geography."},
    {"name": "hyperscaler_capex_quarterly", "table": "fct_hyperscaler_capex_quarterly",
     "order": "calendar_quarter, ticker", "source": SEC, "date_col": "calendar_quarter",
     "description": "Capital expenditure (payments for property & equipment) of Microsoft, Alphabet, Amazon and Meta.",
     "notes": ["Excludes assets acquired under finance leases, which are material for Microsoft."]},
    {"name": "price_indexes_monthly", "table": "fct_price_index_monthly", "order": "series_id, month",
     "source": BLS, "date_col": "month", "description": "CPI computer price indexes and PPI for semiconductors."},
    # private: read for facts.json (display-only) and the event studies, never written to the public
    # tree: Yahoo / Stooq allow use, not redistribution.
    {"name": "stock_prices_daily", "table": "fct_stock_daily", "order": "ticker, trade_date", "private": True,
     "source": PRICES, "date_col": "trade_date", "json_days": 800,
     "description": "Daily closing prices; JSON holds ~2 years, CSV/Parquet hold full history."},
    {"name": "game_player_counts_daily", "table": "fct_player_counts_daily", "order": "sample_date, appid",
     "requires": ("steam_players", "enabled"),
     "source": STEAMAPI, "date_col": "sample_date", "description": "Concurrent players for top Steam games, sampled ~8x daily."},
    {"name": "tsmc_revenue_monthly", "table": "fct_tsmc_revenue_monthly", "order": "month", "source": TSMC,
     "date_col": "month", "optional": True,
     "description": "TSMC consolidated net revenue by month (NT$ million): the foundry behind most GPUs and AI accelerators.",
     "notes": ["basis = reported (the month's own report), comparative (quoted in a later report) or reported_rounded."]},
    {"name": "earnings_releases", "table": "fct_earnings_releases", "order": "ticker, filed", "source": SEC8K,
     "date_col": "filed", "optional": True,
     "description": ("Earnings press releases of the tracked companies: SEC link, quarter end, headline revenue "
                     "and next-quarter guidance parsed from the release (basis press_release), "
                     "checked against the 10-Q once filed.")},
    {"name": "micron_dram_asp", "table": "fct_micron_dram_asp", "order": "fiscal_year, fiscal_quarter, basis",
     "source": MICRON, "date_col": "filed", "optional": True,
     "description": ("Micron's DRAM average-selling-price change as stated in its own 10-Q/10-K, "
                     "parsed to a low/high range, with the sentence and filing URL."),
     "notes": ["fiscal_quarter 0 = full fiscal year. Micron's fiscal year ends around the start of September.",
               "basis: qoq = vs the prior quarter, yoy = vs the same quarter a year earlier, fy = full year vs prior year.",
               "asp_low/asp_high translate Micron's wording (e.g. 'mid-60% range' = 64-66). Ranges are Micron's precision, not ours."]},
    {"name": "nvda_major_customers", "table": "fct_nvda_customer_concentration", "order": "period_end, period_kind, share_pct desc",
     "source": NVDA10Q, "date_col": "period_end", "optional": True,
     "description": ("NVIDIA's direct customers at 10% or more of total revenue, per quarter and fiscal year, as tagged in "
                     "its 10-Q/10-K XBRL, with the filing link. Unnamed; letters are reassigned every period."),
     "notes": ["A period with no customer row (share_pct empty) means the filing tagged no direct customer at 10% or more.",
               "Each period comes from the filing that first reported it; later filings' comparatives are used only for periods no own filing covers."]},
    {"name": "corporate_events", "table": "fct_corporate_events", "order": "filed, ticker, accn, item_code",
     "source": SEC8K_ALL, "date_col": "filed", "optional": True,
     "description": ("Dated corporate events: every Form 8-K item the tracked companies filed (e.g. 5.02 officer "
                     "changes, 1.01 material agreements), with the SEC link. Item code and date only."),
     "notes": ["item_label is the SEC's fixed Form 8-K item title, not a description of the specific event; "
               "read the filing at url for what happened."]},
    {"name": "steam_language_monthly", "table": "fct_steam_language_monthly", "order": "month, language",
     "source": STEAM, "date_col": "month", "optional": True,
     "description": "Steam survey respondents by client language, monthly (share and month-over-month change).",
     "notes": ["A control for sampling swings: a GPU share move that coincides with a Simplified Chinese "
               "swing is likely survey sampling, not the market."]},
    {"name": "us_imports_monthly", "table": "fct_us_imports_monthly", "order": "hs_code, month, cty_code",
     "source": CENSUS, "date_col": "month", "optional": True, "requires": ("census_trade", "publish"),
     "description": "U.S. imports of graphics-card and server customs codes by country of origin."},
    {"name": "companies", "table": "dim_company", "order": "ticker", "source": SEC,
     "description": "Companies tracked."},
    {"name": "source_status", "table": "pipeline_source_status", "order": "source", "source": None,
     "description": "Health of each data source for the site's data-status badge."},
]


def connect():
    if target() == "neon":
        import psycopg2
        conn = psycopg2.connect(os.environ["NEON_DATABASE_URL"])
        return lambda sql: pd.read_sql_query(sql, conn)
    import duckdb
    con = duckdb.connect(str(warehouse_path()), read_only=True)
    return lambda sql: con.execute(sql).df()


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return round(v, 6) if abs(v) < 1e6 else round(v, 2)
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10] if not hasattr(v, "hour") or str(v)[11:19] == "00:00:00" else v.isoformat()
    if hasattr(v, "item"):
        return _clean(v.item())
    return v


def records(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict(orient="records")]


def write_dataset(spec: dict, df: pd.DataFrame, out, generated_at: str) -> dict:
    full = df
    if spec.get("json_days") and spec.get("date_col") and not df.empty:
        cutoff = pd.Timestamp(utcnow().date()) - pd.Timedelta(days=spec["json_days"])
        df = df[pd.to_datetime(df[spec["date_col"]]) >= cutoff]
    last = None
    if spec.get("date_col") and not full.empty:
        last = _clean(pd.to_datetime(full[spec["date_col"]]).max().date())
    meta = {"dataset": spec["name"], "schema_version": SCHEMA_VERSION, "generated_at": generated_at,
            "description": spec["description"], "source": spec.get("source"), "notes": spec.get("notes", []),
            "rows": len(df), "columns": list(full.columns), "last_data_date": last,
            "license_note": "Derived from public sources; cite the original source."}
    (out / f"{spec['name']}.json").write_text(json.dumps({"meta": meta, "data": records(df)}, separators=(",", ":")))
    full.to_csv(out / f"{spec['name']}.csv", index=False)
    full.to_parquet(out / f"{spec['name']}.parquet", index=False)
    return {"name": spec["name"], "rows": len(full), "last_data_date": last,
            "files": [f"{spec['name']}.{ext}" for ext in ("json", "csv", "parquet")],
            "description": spec["description"], "source": spec.get("source")}


# --------------------------------------------------------------------- facts

def _period_q(d) -> str:
    d = pd.Timestamp(d)
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def build_facts(frames: dict[str, pd.DataFrame]) -> list[dict]:
    facts: list[dict] = []

    def add(fid, metric, entity, period, value, unit, source, table):
        v = _clean(value)
        if v is None:
            return
        facts.append({"fact_id": fid, "metric": metric, "entity": entity, "period": period,
                      "value": v, "unit": unit, "source": source, "table": table})

    g = frames.get("gpu_vendor_share_monthly")
    if g is not None and not g.empty:
        months = sorted(pd.to_datetime(g["month"]).unique())[-13:]
        for _, r in g[pd.to_datetime(g["month"]).isin(months)].iterrows():
            p, e = pd.Timestamp(r["month"]).strftime("%Y-%m"), r["vendor"]
            # One basis per fact family, never mixed: gpu_share.* is the share of
            # ALL Steam GPUs (what the site shows); gpu_share_identified.* is the
            # share among NVIDIA/AMD/Intel cards only. Changes are null in
            # flagged survey-glitch months.
            base = f"gpu_share.{e.lower()}.{p}"
            add(base, "gpu_share_of_all_steam_gpus_pct", e, p, r["share_pct"], "pct", "steam", "fct_gpu_share_monthly")
            add(base + ".mom_pp", "gpu_share_of_all_steam_gpus_mom_change_pp", e, p, r["mom_change_pp"], "pp", "steam", "fct_gpu_share_monthly")
            add(base + ".yoy_pp", "gpu_share_of_all_steam_gpus_yoy_change_pp", e, p, r["yoy_change_pp"], "pp", "steam", "fct_gpu_share_monthly")
            ibase = f"gpu_share_identified.{e.lower()}.{p}"
            add(ibase, "gpu_share_of_identified_pct", e, p, r["share_of_identified_pct"], "pct", "steam", "fct_gpu_share_monthly")
            add(ibase + ".mom_pp", "gpu_share_of_identified_mom_change_pp", e, p, r.get("identified_mom_change_pp"), "pp", "steam", "fct_gpu_share_monthly")
            add(ibase + ".yoy_pp", "gpu_share_of_identified_yoy_change_pp", e, p, r.get("identified_yoy_change_pp"), "pp", "steam", "fct_gpu_share_monthly")
            if bool(r.get("is_survey_anomaly")):
                add(f"gpu_share_survey_anomaly.{p}", "steam_survey_sampling_anomaly", "Steam survey", p, 1, "flag", "steam", "fct_gpu_share_monthly")

    c = frames.get("cpu_vendor_share_monthly")
    if c is not None and not c.empty:
        months = sorted(pd.to_datetime(c["month"]).unique())[-13:]
        for _, r in c[pd.to_datetime(c["month"]).isin(months)].iterrows():
            p = pd.Timestamp(r["month"]).strftime("%Y-%m")
            add(f"cpu_share.{r['vendor'].lower()}.{p}", "cpu_share_pct", r["vendor"], p, r["share_pct"], "pct",
                "steam", "fct_cpu_vendor_share_monthly")

    q = frames.get("company_quarterly")
    if q is not None and not q.empty:
        q = q.sort_values("period_end").groupby("ticker").tail(8)
        for _, r in q.iterrows():
            p, t = _period_q(r["calendar_quarter"]), r["ticker"]
            for col, unit in (("revenue", "usd"), ("revenue_yoy", "ratio"), ("gross_margin", "ratio"),
                              ("operating_margin", "ratio"), ("capex", "usd"), ("revenue_ttm", "usd")):
                add(f"{col}.{t.lower()}.{p}", col, t, p, r.get(col), unit, "sec", "fct_company_quarterly")
            add(f"fiscal_label.{t.lower()}.{p}", "fiscal_label", t, p, r.get("fiscal_label"), "label", "sec",
                "fct_company_quarterly")

    s = frames.get("segment_revenue_quarterly")
    if s is not None and not s.empty:
        s = s[s["segment_group"] != "unmapped"]
        recent = sorted(pd.to_datetime(s["calendar_quarter"]).unique())[-8:]
        for _, r in s[pd.to_datetime(s["calendar_quarter"]).isin(recent)].iterrows():
            p, t = _period_q(r["calendar_quarter"]), r["ticker"]
            seg = "".join(ch if ch.isalnum() else "_" for ch in str(r["segment"]).lower()).strip("_")
            add(f"segment_revenue.{t.lower()}.{seg}.{p}", "segment_revenue", f"{t} {r['segment']}", p, r["revenue"],
                "usd", "sec", "fct_segment_revenue_quarterly")
            add(f"segment_revenue_yoy.{t.lower()}.{seg}.{p}", "segment_revenue_yoy", f"{t} {r['segment']}", p,
                r["revenue_yoy"], "ratio", "sec", "fct_segment_revenue_quarterly")

    h = frames.get("hyperscaler_capex_quarterly")
    if h is not None and not h.empty:
        recent = sorted(pd.to_datetime(h["calendar_quarter"]).unique())[-8:]
        for _, r in h[pd.to_datetime(h["calendar_quarter"]).isin(recent)].iterrows():
            p, t = _period_q(r["calendar_quarter"]), r["ticker"]
            add(f"hyperscaler_capex.{t.lower()}.{p}", "hyperscaler_capex", t, p, r["capex"], "usd", "sec",
                "fct_hyperscaler_capex_quarterly")
            add(f"hyperscaler_capex_yoy.{t.lower()}.{p}", "hyperscaler_capex_yoy", t, p, r["capex_yoy"], "ratio", "sec",
                "fct_hyperscaler_capex_quarterly")

    b = frames.get("price_indexes_monthly")
    if b is not None and not b.empty:
        months = sorted(pd.to_datetime(b["month"]).unique())[-13:]
        for _, r in b[pd.to_datetime(b["month"]).isin(months)].iterrows():
            p = pd.Timestamp(r["month"]).strftime("%Y-%m")
            add(f"price_index_yoy.{r['series_id'].lower()}.{p}", "price_index_yoy_pct", r["series_name"], p,
                r["yoy_pct"], "pct", "bls", "fct_price_index_monthly")

    st = frames.get("stock_prices_daily")
    if st is not None and not st.empty:
        st = st.copy()
        st["trade_date"] = pd.to_datetime(st["trade_date"])
        for t, d in st.groupby("ticker"):
            d = d.sort_values("trade_date")
            last = d.iloc[-1]
            p = last["trade_date"].strftime("%Y-%m-%d")
            add(f"close.{t.lower()}.{p}", "close_price", t, p, last["close"], "usd", "prices", "fct_stock_daily")
            for days, label in ((30, "1m"), (365, "1y")):
                prev = d[d["trade_date"] <= last["trade_date"] - pd.Timedelta(days=days)]
                if not prev.empty and prev.iloc[-1]["adj_close"]:
                    add(f"return_{label}.{t.lower()}.{p}", f"total_return_{label}", t, p,
                        last["adj_close"] / prev.iloc[-1]["adj_close"] - 1, "ratio", "prices", "fct_stock_daily")
    return facts


def headline(frames: dict[str, pd.DataFrame], facts: list[dict]) -> dict:
    """Small 'at a glance' payload for the home page hero."""
    out: dict[str, Any] = {}
    g = frames.get("gpu_vendor_share_monthly")
    if g is not None and not g.empty:
        last = pd.to_datetime(g["month"]).max()
        cur = g[pd.to_datetime(g["month"]) == last]
        out["gpu_share"] = {"month": last.strftime("%Y-%m"),
                            "basis": "share_pct = share of all Steam GPUs; *_change_pp on that basis",
                            "is_survey_anomaly": bool(cur["is_survey_anomaly"].any()) if "is_survey_anomaly" in cur else False,
                            "vendors": records(cur[[c for c in ["vendor", "share_pct", "mom_change_pp", "yoy_change_pp",
                                                                "share_of_identified_pct", "identified_mom_change_pp",
                                                                "identified_yoy_change_pp"] if c in cur]])}
    h = frames.get("hyperscaler_capex_quarterly")
    if h is not None and not h.empty:
        tot = h[h["ticker"] == "TOTAL"].sort_values("calendar_quarter")
        if not tot.empty:
            r = tot.iloc[-1]
            out["hyperscaler_capex"] = {"quarter": _period_q(r["calendar_quarter"]), "capex": _clean(r["capex"]),
                                        "capex_yoy": _clean(r["capex_yoy"]), "capex_ttm": _clean(r["capex_ttm"])}
    q = frames.get("company_quarterly")
    if q is not None and not q.empty:
        chips = q[q["ticker"].isin(["NVDA", "AMD", "INTC"])].sort_values("period_end").groupby("ticker").tail(1)
        out["latest_quarter"] = records(chips[["ticker", "fiscal_label", "calendar_quarter", "revenue",
                                               "revenue_yoy", "gross_margin"]])
    b = frames.get("price_indexes_monthly")
    if b is not None and not b.empty:
        comp = b[b["series_id"] == "CUUR0000SEEE01"].sort_values("month")
        comp = comp[comp["yoy_pct"].notna()]  # BLS skipped Oct 2025; fall back to the latest month with a YoY
        if not comp.empty:
            r = comp.iloc[-1]
            out["computer_prices"] = {"month": pd.Timestamp(r["month"]).strftime("%Y-%m"),
                                      "yoy_pct": _clean(r["yoy_pct"]), "real_yoy_pct": _clean(r["real_yoy_pct"])}
    out["fact_count"] = len(facts)
    return out


def publishable(spec: dict) -> bool:
    req = spec.get("requires")
    if not req:
        return True
    from gmm.core import load_sources_config
    return bool(load_sources_config().get(req[0], {}).get(req[1]))


# ------------------------------------------------------------- Keepa (licensed)
# Keepa API terms (T&C s.18(7), version 2026-11-16) allow displaying prices,
# charts and statistics derived from API data to site visitors, but not
# supplying the data itself as downloads, feeds, datasets or an API. So
# Keepa-derived figures are written only as one display file for the site's
# charts: per-model weekly summaries plus the latest snapshot. Never CSV or
# Parquet, never listed as a dataset in the manifest, never per listing/ASIN.
# s.18(8): after the subscription ends, mode 'archived' freezes the display
# file (stamped with the archive date) and the raw data is purged.
KEEPA_DISPLAY = "display/gpu_street_prices.json"


def keepa_mode() -> str:
    """'off' | 'live' | 'archived' for Keepa-derived output."""
    from gmm.core import load_sources_config
    c = load_sources_config().get("keepa", {})
    if c.get("terminated_on"):
        return "archived"
    return "live" if c.get("enabled") and c.get("publish_derived") else "off"


def keepa_publishable() -> bool:
    """For downstream code (analytics, site): may Keepa-derived figures be published fresh?"""
    return keepa_mode() == "live"


def export_keepa_display(q, out, generated_at: str) -> dict | None:
    # Written straight to the held (private) copy: see gmm.licensing.DISPLAY_ONLY.
    from gmm.licensing import SITE_DISPLAY
    (out / KEEPA_DISPLAY).unlink(missing_ok=True)
    path = private_dir() / SITE_DISPLAY / out.name / KEEPA_DISPLAY
    mode = keepa_mode()
    if mode == "off":
        if path.exists():
            path.unlink()
        return None
    if mode == "archived":
        # Frozen: the charts already shown stay up (s.18(8) leaves results delivered
        # during the term unaffected) but are never refreshed from stored data.
        from gmm.core import load_sources_config
        if path.exists():
            payload = json.loads(path.read_text())
            if payload["meta"].get("mode") != "archived":
                payload["meta"].update({"mode": "archived",
                                        "archived_on": str(load_sources_config()["keepa"]["terminated_on"])})
                path.write_text(json.dumps(payload, separators=(",", ":")))
        return {"file": KEEPA_DISPLAY, "mode": "archived"}
    try:
        weekly = q("select * from marts.fct_gpu_model_prices_weekly order by gpu_model, variant, week")
        latest = q("""select * from marts.fct_gpu_model_prices_daily
                      where price_date = (select max(price_date) from marts.fct_gpu_model_prices_daily)
                      order by gpu_model, variant""")
    except Exception as e:
        log.warning("keepa display export skipped: %s", e)
        return None
    if weekly.empty:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"meta": {"generated_at": generated_at, "mode": "live", "archived_on": None,
                        "attribution": {"text": "Data by Keepa", "url": "https://keepa.com"},
                        "description": "Amazon.com street prices per GPU model vs US launch MSRP, "
                                       "summarised over the listings we track. For display on this site only.",
                        "license_note": "Display only. Not an open dataset: Keepa's terms do not allow "
                                        "redistributing this data."},
               "latest": records(latest), "weekly": records(weekly)}
    path.write_text(json.dumps(payload, separators=(",", ":")))
    return {"file": KEEPA_DISPLAY, "mode": "live", "models": int(latest[["gpu_model", "variant"]].drop_duplicates().shape[0])}


TABLE_SECTION = {"fct_company_quarterly": "revenue", "fct_segment_revenue_quarterly": "revenue",
                 "fct_geographic_revenue_quarterly": "revenue", "fct_hyperscaler_capex_quarterly": "capex",
                 "fct_gpu_share_monthly": "share", "fct_gpu_model_share_monthly": "share",
                 "fct_cpu_vendor_share_monthly": "share", "fct_price_index_monthly": "prices"}
HEADLINE_SECTION = {"gpu_share": "share", "hyperscaler_capex": "capex", "latest_quarter": "revenue",
                    "computer_prices": "prices"}


def _read_json(path) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def export(held: set[str] | None = None) -> dict:
    """Write public/v1. Datasets in a `held` section (a verification check
    failed) are NOT rewritten: their files stay at the last verified version,
    and so do their facts and headline entries."""
    held = held or set()
    out = public_dir()
    q = connect()
    generated_at = utcnow().isoformat()
    old_manifest = {d["name"]: d for d in ((_read_json(out / "manifest.json") or {}).get("datasets") or [])}
    manifest, frames, kept = [], {}, []
    for spec in DATASETS:
        if not publishable(spec):
            for old in out.glob(f"{spec['name']}.*"):
                old.unlink()  # never leave a previously published copy behind
            continue
        if TABLE_SECTION.get(spec["table"]) in held and spec["name"] in old_manifest:
            manifest.append({**old_manifest[spec["name"]], "held": True})
            kept.append(spec["name"])
            continue
        try:
            df = q(f"select * from marts.{spec['table']} order by {spec['order']}")
        except Exception:
            if spec.get("optional"):
                continue
            raise
        frames[spec["name"]] = df
        if spec.get("private"):
            for old in out.glob(f"{spec['name']}.*"):
                old.unlink()
            continue
        manifest.append(write_dataset(spec, df, out, generated_at))
    keepa_display = export_keepa_display(q, out, generated_at)
    hold_display_only(out.parent, private_dir())
    licensing_violations = scrub_public(out.parent)
    if licensing_violations:
        raise RuntimeError(f"raw Keepa data found in the public tree and removed: {licensing_violations}")
    facts = build_facts(frames)
    if held:
        old_facts = (_read_json(out / "facts.json") or {}).get("data") or []
        facts += [f for f in old_facts if TABLE_SECTION.get(f.get("table")) in held]
    head = headline(frames, facts)
    if held:
        old_head = _read_json(out / "headline.json") or {}
        for key, sec in HEADLINE_SECTION.items():
            if sec in held:
                if key in old_head:
                    head[key] = old_head[key]
                else:
                    head.pop(key, None)
    (out / "facts.json").write_text(json.dumps({"meta": {"generated_at": generated_at, "schema_version": SCHEMA_VERSION,
                                                         "description": "Citable facts with stable ids for the AI briefing checker.",
                                                         "held_sections": sorted(held)},
                                                "data": facts}, separators=(",", ":")))
    (out / "headline.json").write_text(json.dumps({"generated_at": generated_at, **head,
                                                   "held_sections": sorted(held)}, indent=1))
    (out / "manifest.json").write_text(json.dumps({"schema_version": SCHEMA_VERSION, "generated_at": generated_at,
                                                   "datasets": manifest,
                                                   "extras": ["facts.json", "headline.json", "status.json",
                                                              "verification.json", "locked_figures.json"]}, indent=1))
    return {"datasets": len(manifest), "facts": len(facts), "held_datasets": kept, "keepa_display": keepa_display}


def write_status(report: dict) -> None:
    """Always written, even when the publish gate blocks the data export, so
    the site can show 'data held at last good version' with the reason."""
    from gmm.load import read_state_table

    st = read_state_table()
    payload = {"generated_at": utcnow().isoformat(), "run_status": report.get("status"),
               "published": report.get("published"), "gate": report.get("gate"),
               "dbt": {k: report.get("dbt", {}).get(k) for k in ("models", "tests", "passed")}
               | {"errors": len(report.get("dbt", {}).get("errors", [])),
                  "warnings": len(report.get("dbt", {}).get("warnings", []))},
               "sources": records(st)}
    (public_dir() / "status.json").write_text(json.dumps(payload, indent=1, default=str))
