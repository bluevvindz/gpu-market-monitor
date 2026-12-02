"""Buy-or-wait signal per GPU model from daily street prices vs MSRP."""
from __future__ import annotations

import pandas as pd

LOOKBACK_DAYS = 365


def daily_best_price(prices: pd.DataFrame) -> pd.DataFrame:
    """Lowest in-stock price per model per day across listings."""
    p = prices[prices["in_stock"]].copy()
    p["date"] = pd.to_datetime(p["date"])
    return p.groupby(["gpu_model", "vendor", "date"], as_index=False)["price_usd"].min()


def classify(pct_vs_msrp: float, percentile: float) -> str:
    if percentile <= 25 and pct_vs_msrp <= 5:
        return "buy"
    if percentile >= 75 or pct_vs_msrp > 20:
        return "wait"
    return "fair"


def price_signals(prices: pd.DataFrame, msrp: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    best = daily_best_price(prices).merge(msrp[["gpu_model", "msrp_usd", "launch_date"]], on="gpu_model", how="inner")
    best["pct_vs_msrp"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    rows = []
    for model, g in best.groupby("gpu_model"):
        g = g.sort_values("date")
        last = g.iloc[-1]
        window = g[g["date"] > last["date"] - pd.Timedelta(days=LOOKBACK_DAYS)]
        pctile = float((window["price_usd"] < last["price_usd"]).mean() * 100)
        last90 = g[g["date"] > last["date"] - pd.Timedelta(days=90)]
        trend30 = g[g["date"] > last["date"] - pd.Timedelta(days=30)]["price_usd"]
        rows.append(dict(
            gpu_model=model, vendor=last["vendor"], msrp_usd=float(last["msrp_usd"]),
            price_usd=float(last["price_usd"]), price_date=last["date"].date().isoformat(),
            pct_vs_msrp=round(float(last["pct_vs_msrp"]), 1),
            low_90d=float(last90["price_usd"].min()), high_90d=float(last90["price_usd"].max()),
            percentile_365d=round(pctile, 0),
            change_30d_pct=round(float(trend30.iloc[-1] / trend30.iloc[0] - 1) * 100, 1) if len(trend30) > 1 else None,
            signal=classify(float(last["pct_vs_msrp"]), pctile),
        ))
    current = pd.DataFrame(rows).sort_values(["vendor", "msrp_usd"])
    weekly = (best.set_index("date").groupby("gpu_model")["price_usd"].resample("W-MON").min()
              .reset_index().dropna())
    weekly = weekly.merge(msrp[["gpu_model", "msrp_usd", "vendor"]], on="gpu_model")
    return current, weekly


def monthly_premium(prices: pd.DataFrame, msrp: pd.DataFrame) -> pd.DataFrame:
    """Median % premium over MSRP per vendor per month (input to squeeze and elasticity)."""
    best = daily_best_price(prices).merge(msrp[["gpu_model", "msrp_usd"]], on="gpu_model")
    best["premium_pct"] = (best["price_usd"] / best["msrp_usd"] - 1) * 100
    best["month"] = best["date"].dt.to_period("M").dt.to_timestamp()
    by_vendor = best.groupby(["month", "vendor"], as_index=False)["premium_pct"].median()
    overall = best.groupby("month", as_index=False)["premium_pct"].median().assign(vendor="All")
    return pd.concat([by_vendor, overall], ignore_index=True)
