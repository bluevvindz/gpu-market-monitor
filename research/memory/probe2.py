"""One-off research probe #2 for the memory-squeeze review. Not part of the pipeline.

Answers the hostile review: (a) does the GPU premium hold with Amazon-sold prices only and a fixed
card set, (b) the vendor path month by month, (c) a same-retailer CPU control and the memory kits.
Outputs are monthly statistics and indexes only: no ASINs, no listing-level prices.
"""
from __future__ import annotations

import json
import os
import traceback
from pathlib import Path

import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

OUT = Path("research/memory/out2"); OUT.mkdir(parents=True, exist_ok=True)
LOG = []


def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)


def daily(df: pd.DataFrame) -> pd.DataFrame:
    """Keepa change events -> one row per listing-day per series (forward-filled up to 30 days)."""
    df = df.copy(); df["observed_at"] = pd.to_datetime(df["observed_at"], utc=True)
    out = []
    for (asin, series), g in df.groupby(["asin", "series"]):
        g = g.sort_values("observed_at").drop_duplicates("observed_at", keep="last")
        s = g.set_index("observed_at")["price_usd"]
        s.index = s.index.floor("D"); s = s[~s.index.duplicated(keep="last")]
        idx = pd.date_range(s.index.min(), min(s.index.max() + pd.Timedelta(days=1), pd.Timestamp.now(tz="UTC").floor("D")), freq="D")
        d = s.reindex(idx).ffill(limit=30)
        m = g.iloc[0]
        out.append(pd.DataFrame({"day": idx, "asin": asin, "series": series, "price": d.values,
                                 "gpu_model": m.gpu_model, "variant": m.variant, "vendor": m.vendor}))
    d = pd.concat(out).dropna(subset=["price"])
    d["month"] = d.day.dt.tz_localize(None).dt.to_period("M").dt.to_timestamp()
    return d


def month_stats(d: pd.DataFrame, keys: list[str], lo=None, hi=None) -> pd.DataFrame:
    """Per key-month: median over days of the cheapest listing (any seller) and of the cheapest Amazon-sold one."""
    if lo is not None:
        d = d[(d.price > lo(d)) & (d.price < hi(d))]
    anys = d.groupby(["day", "month", *keys])["price"].min().reset_index()
    amz = d[d.series == "amazon"].groupby(["day", "month", *keys])["price"].min().reset_index()
    a = anys.groupby(["month", *keys]).agg(any_median=("price", "median"), any_days=("price", "size"))
    b = amz.groupby(["month", *keys]).agg(amazon_median=("price", "median"), amazon_days=("price", "size"))
    n = d.groupby(["month", *keys])["asin"].nunique().rename("listings")
    return a.join(b, how="left").join(n).reset_index()


def gpus():
    p = Path(os.environ.get("GMM_PRIVATE_DIR", "data_private")) / "raw/keepa_prices/keepa_prices.parquet"
    df = pd.read_parquet(p)
    df = df[df.vendor.isin(["NVIDIA", "AMD", "Intel"])]
    log("gpu rows", len(df), "asins", df.asin.nunique())
    cat = pd.read_csv("transform/seeds/gpu_catalog.csv")
    d = daily(df).merge(cat[["gpu_model", "variant", "msrp_usd", "generation"]], on=["gpu_model", "variant"], how="left")
    d = d[(d.price > 0.5 * d.msrp_usd) & (d.price < 6 * d.msrp_usd)]
    m = month_stats(d, ["gpu_model", "variant", "vendor", "generation", "msrp_usd"])
    m = m[m.month >= "2024-06-01"]
    m.round(1).to_csv(OUT / "gpu_variant_month.csv", index=False)
    log("gpu variant-months", len(m))


def controls():
    import datetime as dt

    from gmm.core import Http, read_csv_config
    from gmm.sources import keepa as K
    key = os.environ.get("KEEPA_API_KEY")
    if not key:
        log("no KEEPA_API_KEY"); return
    api = K.Keepa(Http(), key, 1, 20.0, 50)
    rows = read_csv_config("retail_controls.csv")
    listings: dict = {}
    K.discover_controls(api, rows, listings, 4, 30, set())
    meta = {}
    for v in listings.values():
        log("control", v["gpu_model"], "matched", len(v["asins"]), "|", " || ".join(a["title"][:90] for a in v["asins"]))
        for a in v["asins"]:
            meta[a["asin"]] = v
    asins = sorted(meta)
    recs = []
    for i in range(0, len(asins), 100):
        b = asins[i:i + 100]
        if not api.afford(3 * len(b)):
            log("out of tokens"); break
        j = api.get("product", asin=",".join(b), history=1, buybox=1)
        for p in j.get("products") or []:
            v = meta[p["asin"]]; csvs = p.get("csv") or []
            for idx, (name, stride) in K.SERIES.items():
                for ts, price in K.decode(csvs[idx] if idx < len(csvs) else None, stride):
                    recs.append({"asin": p["asin"], "gpu_model": v["gpu_model"], "variant": v["variant"], "vendor": "Control",
                                 "series": name, "observed_at": ts, "price_usd": price})
    log("control points", len(recs), "tokens used", api.tokens_used)
    d = daily(pd.DataFrame(recs))
    m = month_stats(d, ["gpu_model", "variant"])
    m = m[m.month >= "2024-06-01"]
    # index only (base Sep 2025 = 100), no prices
    out = []
    for (prod, typ), g in m.groupby(["gpu_model", "variant"]):
        g = g.set_index("month")
        for col in ("any_median", "amazon_median"):
            base = g[col].get(pd.Timestamp("2025-09-01"))
            if base and base == base:
                g[col.replace("_median", "_index")] = g[col] / base * 100
        g = g.drop(columns=[c for c in ("any_median", "amazon_median") if c in g])
        out.append(g.reset_index().rename(columns={"gpu_model": "product", "variant": "product_type"}))
    pd.concat(out).round(1).to_csv(OUT / "control_month_index.csv", index=False)


for name, fn in [("gpus", gpus), ("controls", controls)]:
    try:
        fn()
    except Exception:
        log(name, "FAILED", traceback.format_exc())
(OUT / "log.txt").write_text("\n".join(LOG))
