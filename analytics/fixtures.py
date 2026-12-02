"""SAMPLE warehouse for development only.

Builds warehouse/sample.duckdb with the same mart tables and columns the pipeline
produces, filled with synthetic numbers and fictional GPU names. Nothing here is
real market data; everything built from it is flagged `sample: true`.
"""
from __future__ import annotations

import sys

import duckdb
import numpy as np
import pandas as pd

RNG = np.random.default_rng(42)


def _quarters(start="2020-01-01", end="2026-07-01"):
    return pd.date_range(start, end, freq="QS")


def company_quarterly() -> tuple[pd.DataFrame, pd.DataFrame]:
    seg_rows, co_rows = [], []
    q = _quarters()
    n = len(q)
    t = np.arange(n)
    specs = {
        "NVDA": {"data_center": 2.0e9 * np.exp(0.17 * t), "gaming": 2.5e9 + 0.04e9 * t},
        "AMD": {"data_center": 0.9e9 * np.exp(0.07 * t), "gaming": 1.6e9 - 0.02e9 * t, "client": 2.0e9 + 0.01e9 * t},
        "INTC": {"data_center": 6.5e9 - 0.05e9 * t, "client": 9.5e9 - 0.03e9 * t},
    }
    for tk, segs in specs.items():
        total = np.zeros(n)
        for seg, base in segs.items():
            season = 1 + 0.04 * np.sin(2 * np.pi * (t % 4) / 4)
            rev = np.maximum(base * season * (1 + RNG.normal(0, 0.04, n)), 1e8)
            total += rev
            for i in range(n):
                seg_rows.append(dict(ticker=tk, period_end=q[i] + pd.offsets.QuarterEnd(0),
                                     calendar_quarter=q[i], segment=seg, segment_raw=seg,
                                     axis="srt:ProductOrServiceAxis", revenue=rev[i]))
        for i in range(n):
            co_rows.append(dict(ticker=tk, period_end=q[i] + pd.offsets.QuarterEnd(0),
                                calendar_quarter=q[i], revenue=total[i]))
    seg = pd.DataFrame(seg_rows)
    seg["revenue_yoy"] = seg.groupby(["ticker", "segment"])["revenue"].pct_change(4)
    co = pd.DataFrame(co_rows)
    co["revenue_yoy"] = co.groupby("ticker")["revenue"].pct_change(4)
    co["revenue_qoq"] = co.groupby("ticker")["revenue"].pct_change(1)
    return co, seg


def capex() -> pd.DataFrame:
    q = _quarters()
    t = np.arange(len(q))
    rows = []
    for tk, base, g in [("MSFT", 4e9, 0.07), ("GOOGL", 5e9, 0.06), ("AMZN", 9e9, 0.05), ("META", 3.5e9, 0.07)]:
        vals = base * np.exp(g * t) * (1 + RNG.normal(0, 0.05, len(q)))
        rows += [dict(calendar_quarter=q[i], ticker=tk, capex=vals[i]) for i in range(len(q))]
    df = pd.DataFrame(rows)
    tot = df.groupby("calendar_quarter", as_index=False)["capex"].sum().assign(ticker="TOTAL")
    df = pd.concat([df, tot], ignore_index=True).sort_values(["ticker", "calendar_quarter"])
    df["capex_ttm"] = df.groupby("ticker")["capex"].transform(lambda s: s.rolling(4).sum())
    df["capex_yoy"] = df.groupby("ticker")["capex"].pct_change(4)
    return df


def gpu_share() -> tuple[pd.DataFrame, pd.DataFrame]:
    m = pd.date_range("2021-01-01", "2026-11-01", freq="MS")
    n = len(m)
    amd = 16 + np.cumsum(RNG.normal(0, 0.35, n))
    intel = np.clip(6 + np.cumsum(RNG.normal(0.02, 0.15, n)), 3, 12)
    nv = 100 - amd - intel - 1.0
    rows = []
    for v, s in [("NVIDIA", nv), ("AMD", amd), ("Intel", intel)]:
        for i in range(n):
            rows.append(dict(month=m[i], vendor=v, share_pct=s[i], share_of_identified_pct=s[i] / 99.0 * 100))
    df = pd.DataFrame(rows).sort_values(["vendor", "month"])
    df["mom_change_pp"] = df.groupby("vendor")["share_pct"].diff(1)
    df["yoy_change_pp"] = df.groupby("vendor")["share_pct"].diff(12)
    models = []
    names = [("Sample-N60", "NVIDIA"), ("Sample-N70", "NVIDIA"), ("Sample-N80", "NVIDIA"),
             ("Sample-A70", "AMD"), ("Sample-A90", "AMD"), ("Sample-I58", "Intel")]
    for i, mo in enumerate(m[-24:]):
        shares = np.abs(np.array([6, 4.5, 2.5, 2.2, 1.1, 0.6]) + RNG.normal(0, 0.2, 6))
        order = np.argsort(-shares)
        for rank, j in enumerate(order, 1):
            models.append(dict(month=mo, gpu_model=names[j][0], vendor=names[j][1], is_laptop=False,
                               share_pct=shares[j], rank=rank))
    return df, pd.DataFrame(models)


def gpu_prices() -> pd.DataFrame:
    """Model-level daily prices in the shape of the pipeline's fct_gpu_model_prices_daily."""
    msrp = pd.DataFrame([
        ("Sample-N60", "NVIDIA", "2025-04-01", 299), ("Sample-N70", "NVIDIA", "2025-03-01", 549),
        ("Sample-N80", "NVIDIA", "2025-01-30", 999), ("Sample-A70", "AMD", "2025-03-06", 549),
        ("Sample-A90", "AMD", "2025-03-06", 599), ("Sample-I58", "Intel", "2024-12-13", 249),
    ], columns=["gpu_model", "vendor", "launch_date", "msrp_usd"])
    days = pd.date_range(end="2026-12-01", periods=420, freq="D")
    rows = []
    for _, r in msrp.iterrows():
        walk = np.cumsum(RNG.normal(0, 0.006, len(days)))
        premium = 0.15 * np.exp(-np.arange(len(days)) / 200) + walk
        for k in range(2):
            p = r.msrp_usd * (1 + premium + RNG.normal(0, 0.02, len(days)) + 0.03 * k)
            for d, price in zip(days, p):
                rows.append(dict(date=d, asin=f"{r.gpu_model}-{k}", gpu_model=r.gpu_model, vendor=r.vendor,
                                 price_usd=round(float(price), 2), in_stock=bool(RNG.random() > 0.05)))
    l = pd.DataFrame(rows)
    l = l[l["in_stock"]]
    agg = l.groupby(["date", "gpu_model", "vendor"], as_index=False).agg(
        listings_in_stock=("price_usd", "size"), min_price_usd=("price_usd", "min"),
        median_price_usd=("price_usd", "median")).rename(columns={"date": "price_date"})
    agg = agg.merge(msrp[["gpu_model", "msrp_usd"]], on="gpu_model").assign(variant="")
    for c in ("min", "median"):
        agg[f"{c}_vs_msrp_pct"] = 100 * (agg[f"{c}_price_usd"] / agg["msrp_usd"] - 1)
    return agg


def price_index() -> pd.DataFrame:
    m = pd.date_range("2020-01-01", "2026-10-01", freq="MS")
    v = 100 * np.exp(np.cumsum(RNG.normal(-0.002, 0.006, len(m))))
    df = pd.DataFrame(dict(month=m, series_id="SAMPLE01", series_name="Computers and peripherals (sample)", index_value=v))
    df["mom_pct"] = df["index_value"].pct_change(1)
    df["yoy_pct"] = df["index_value"].pct_change(12)
    return df


def build(path: str = "warehouse/sample.duckdb") -> str:
    co, seg = company_quarterly()
    share, model_share = gpu_share()
    prices = gpu_prices()
    tables = {
        "fct_company_quarterly": co, "fct_segment_revenue_quarterly": seg,
        "fct_hyperscaler_capex_quarterly": capex(), "fct_gpu_share_monthly": share,
        "fct_gpu_model_share_monthly": model_share, "fct_gpu_model_prices_daily": prices,
        "fct_price_index_monthly": price_index(),
        "pipeline_source_status": pd.DataFrame([
            dict(source=s, status="ok", last_success_at=pd.Timestamp("2026-12-01 06:00"))
            for s in ["sec_edgar", "steam_survey", "bls", "keepa"]]),
    }
    con = duckdb.connect(path)
    con.execute("create schema if not exists marts")
    for name, df in tables.items():
        con.register("_df", df)
        con.execute(f"create or replace table marts.{name} as select * from _df")
        con.unregister("_df")
    con.close()
    return path


if __name__ == "__main__":
    print(build(*sys.argv[1:]))
