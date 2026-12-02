"""Buy-or-wait signal per GPU model from daily street prices vs MSRP.

Input is the pipeline's model-level table (fct_gpu_model_prices_daily): one row per
day, model and memory variant, already summarised over listings and joined to MSRP.
Nothing here sees or emits individual listings."""
from __future__ import annotations

import pandas as pd

LOOKBACK_DAYS = 365


KEYS = ["gpu_model", "variant"]


def daily_best_price(prices: pd.DataFrame) -> pd.DataFrame:
    """Lowest in-stock price per model and variant per day, with its MSRP."""
    p = prices.rename(columns={"price_date": "date", "min_price_usd": "price_usd"}).copy()
    if "variant" not in p.columns:
        p["variant"] = ""
    p["variant"] = p["variant"].fillna("")
    p["date"] = pd.to_datetime(p["date"])
    p = p[p["price_usd"].notna() & p["msrp_usd"].notna()]
    return p[["gpu_model", "variant", "vendor", "date", "price_usd", "msrp_usd"]]


def classify(pct_vs_msrp: float, percentile: float) -> str:
    if percentile <= 25 and pct_vs_msrp <= 5:
        return "buy"
    if percentile >= 75 or pct_vs_msrp > 20:
        return "wait"
    return "fair"


def price_signals(prices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    best = daily_best_price(prices)
    best["pct_vs_msrp"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    rows = []
    for (model, variant), g in best.groupby(KEYS):
        g = g.sort_values("date")
        last = g.iloc[-1]
        window = g[g["date"] > last["date"] - pd.Timedelta(days=LOOKBACK_DAYS)]
        pctile = float((window["price_usd"] < last["price_usd"]).mean() * 100)
        last90 = g[g["date"] > last["date"] - pd.Timedelta(days=90)]
        trend30 = g[g["date"] > last["date"] - pd.Timedelta(days=30)]["price_usd"]
        rows.append(dict(
            gpu_model=model, variant=variant, vendor=last["vendor"], msrp_usd=float(last["msrp_usd"]),
            price_usd=float(last["price_usd"]), price_date=last["date"].date().isoformat(),
            pct_vs_msrp=round(float(last["pct_vs_msrp"]), 1),
            low_90d=float(last90["price_usd"].min()), high_90d=float(last90["price_usd"].max()),
            percentile_365d=round(pctile, 0),
            change_30d_pct=round(float(trend30.iloc[-1] / trend30.iloc[0] - 1) * 100, 1) if len(trend30) > 1 else None,
            signal=classify(float(last["pct_vs_msrp"]), pctile),
        ))
    current = pd.DataFrame(rows).sort_values(["vendor", "msrp_usd"])
    # Weeks run Monday to Sunday and are labelled by their Monday, so the current week never
    # carries a future date.
    weekly = (best.set_index("date").groupby(KEYS)["price_usd"]
              .resample("W-MON", label="left", closed="left").min()
              .reset_index().dropna())
    weekly = weekly.merge(best[KEYS + ["msrp_usd", "vendor"]].drop_duplicates(KEYS), on=KEYS)
    return current, weekly


def monthly_premium(prices: pd.DataFrame) -> pd.DataFrame:
    """Median % premium over MSRP per vendor per month (input to the squeeze test)."""
    best = daily_best_price(prices)
    best["premium_pct"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    best["month"] = best["date"].dt.to_period("M").dt.to_timestamp()
    by_vendor = best.groupby(["month", "vendor"], as_index=False)["premium_pct"].median()
    overall = best.groupby("month", as_index=False)["premium_pct"].median().assign(vendor="All")
    return pd.concat([by_vendor, overall], ignore_index=True)
