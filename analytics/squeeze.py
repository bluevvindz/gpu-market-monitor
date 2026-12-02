"""AI squeeze index: does data-center demand line up with gaming GPU price premiums?

Exploratory. Reports a correlation and an OLS slope with HAC (Newey-West) errors,
and says plainly when the overlap is too short to conclude anything.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

MIN_MONTHS = 12


def nvda_dc_share_monthly(seg: pd.DataFrame) -> pd.DataFrame:
    n = seg[seg["ticker"] == "NVDA"].copy()
    n["is_dc"] = n["segment"].str.contains("data", case=False)
    q = n.groupby("calendar_quarter").apply(
        lambda g: g.loc[g["is_dc"], "revenue"].sum() / g["revenue"].sum() * 100, include_groups=False
    ).rename("dc_share_pct").reset_index()
    q["calendar_quarter"] = pd.to_datetime(q["calendar_quarter"])
    months = []
    for _, r in q.iterrows():
        for k in range(3):
            months.append(dict(month=r["calendar_quarter"] + pd.DateOffset(months=k), dc_share_pct=r["dc_share_pct"]))
    return pd.DataFrame(months)


def squeeze_index(seg: pd.DataFrame, premium: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    dc = nvda_dc_share_monthly(seg)
    prem = premium[premium["vendor"] == "All"][["month", "premium_pct"]]
    df = dc.merge(prem, on="month", how="inner").sort_values("month")
    stats: dict = {"n_months": int(len(df)), "conclusive": False}
    if len(df) >= MIN_MONTHS and df["dc_share_pct"].std() > 0:
        X = sm.add_constant(df["dc_share_pct"])
        fit = sm.OLS(df["premium_pct"], X).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
        lo, hi = fit.conf_int().loc["dc_share_pct"]
        stats.update(
            correlation=round(float(df["dc_share_pct"].corr(df["premium_pct"])), 2),
            slope_pp_per_pp=round(float(fit.params["dc_share_pct"]), 3),
            slope_ci95=[round(float(lo), 3), round(float(hi), 3)],
            p_value=round(float(fit.pvalues["dc_share_pct"]), 3),
        )
        stats["conclusive"] = bool(stats["p_value"] < 0.05 and len(df) >= 24)
    stats["note"] = ("Correlation, not causation. Data-center share is quarterly and repeated across its three "
                     "months, so the effective sample is about a third of n_months.")
    return df, stats
