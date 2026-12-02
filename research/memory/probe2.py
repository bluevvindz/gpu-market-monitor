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
        # out-of-stock events are null prices: keep them as a -1 sentinel through the forward fill,
        # so a gap after "no offer" stays a gap instead of carrying the last in-stock price forward
        s = g.set_index("observed_at")["price_usd"].fillna(-1.0)
        s.index = s.index.floor("D"); s = s[~s.index.duplicated(keep="last")]
        idx = pd.date_range(s.index.min(), pd.Timestamp.now(tz="UTC").floor("D"), freq="D")
        d = s.reindex(idx).ffill(limit=30)
        d = d.where(d > 0)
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
    m = m[(m.month >= "2025-06-01") & m.generation.fillna("").str.contains("RTX 50|RX 9000")
          & (m.gpu_model != "NVIDIA GeForce RTX 5090") & m.vendor.isin(["NVIDIA", "AMD"])]
    m["p_any"] = (m.any_median / m.msrp_usd - 1) * 100
    m["p_amz"] = (m.amazon_median / m.msrp_usd - 1) * 100
    m["card"] = m.gpu_model + " " + m.variant
    # Aggregates only (Keepa s.18): vendor medians per month, coverage, and the card table the site shows.
    rows = []
    for (mo, v), g in m.groupby(["month", "vendor"]):
        full = g[g.any_days >= 20]; amz = g[g.amazon_days.fillna(0) >= 20]
        rows.append({"month": mo, "vendor": v, "cards": len(g), "cards_20d_any": len(full), "premium_any": full.p_any.median(),
                     "cards_20d_amazon": len(amz), "premium_amazon": amz.p_amz.median(),
                     "amazon_in_stock_day_share": (g.amazon_days.fillna(0) / g.any_days).median()})
    agg = pd.DataFrame(rows)
    allm = m[m.any_days >= 20].groupby("month").agg(all_any=("p_any", "median"), n=("card", "size"))
    alla = m[m.amazon_days.fillna(0) >= 20].groupby("month").agg(all_amazon=("p_amz", "median"), n_amz=("card", "size"))
    agg.round(1).to_csv(OUT / "gpu_vendor_month.csv", index=False)
    allm.join(alla).round(1).to_csv(OUT / "gpu_all_month.csv")
    base = m[m.month.between("2025-09-01", "2025-11-30") & (m.any_days >= 20)].groupby("card")[["p_any", "p_amz"]].mean()
    late = m[m.month.between("2026-10-01", "2026-11-30") & (m.any_days >= 20)].groupby("card")[["p_any", "p_amz"]].mean()
    base.join(late, lsuffix="_base", rsuffix="_late").round(0).to_csv(OUT / "gpu_card_change.csv")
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
    ci = pd.concat(out)
    agg = ci.groupby(["month", "product_type"]).agg(products=("product", "nunique"),
                                                   any_index=("any_index", "median"),
                                                   amazon_index=("amazon_index", "median") if "amazon_index" in ci else ("any_index", "size"))
    agg.round(1).to_csv(OUT / "control_type_month_index.csv")
    log("per-product Nov-2026 index:", ci[ci.month == "2026-11-01"][["product", "any_index"]].round(0).to_dict("records"))


for name, fn in [("gpus", gpus), ("controls", controls)]:
    try:
        fn()
    except Exception:
        log(name, "FAILED", traceback.format_exc())
(OUT / "log.txt").write_text("\n".join(LOG))
