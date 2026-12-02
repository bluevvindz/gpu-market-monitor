"""AI squeeze index: does data-center demand line up with gaming GPU price premiums?

Exploratory. Reports a correlation and an OLS slope with HAC (Newey-West) errors,
and says plainly when the overlap is too short to conclude anything.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

MIN_MONTHS = 12
MIN_QUARTERS = 12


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


def quarterly_levels(df: pd.DataFrame) -> pd.DataFrame:
    """One row per quarter with all three months of prices: data-center share and the mean premium."""
    if df.empty:
        return pd.DataFrame(columns=["quarter", "dc_share_pct", "premium_pct"])
    q = df.assign(quarter=pd.to_datetime(df["month"]).dt.to_period("Q").dt.start_time).groupby("quarter").agg(
        dc_share_pct=("dc_share_pct", "first"), premium_pct=("premium_pct", "mean"), months=("month", "size"))
    return q[q["months"] == 3].drop(columns="months").reset_index()


def squeeze_index(seg: pd.DataFrame, premium: pd.DataFrame, dc_share: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict]:
    """Monthly series for charts, plus a test on quarter-over-quarter changes.

    Data-center share is quarterly, so the test is run on quarters, and on changes rather than
    levels: two series that both trend upward correlate in levels whether or not they are related.
    `dc_share` is data-center revenue over reported company revenue (calendar_quarter, dc_share_pct).
    """
    if dc_share is not None and not dc_share.empty:
        q = dc_share[["calendar_quarter", "dc_share_pct"]].assign(calendar_quarter=pd.to_datetime(dc_share["calendar_quarter"]))
        dc = pd.DataFrame([dict(month=r.calendar_quarter + pd.DateOffset(months=k), dc_share_pct=r.dc_share_pct)
                           for r in q.itertuples() for k in range(3)])
    else:
        dc = nvda_dc_share_monthly(seg)
    prem = premium[premium["vendor"] == "All"][["month", "premium_pct"]]
    df = dc.merge(prem, on="month", how="inner").sort_values("month")
    qd = df.assign(quarter=pd.to_datetime(df["month"]).dt.to_period("Q")).groupby("quarter").agg(
        dc_share_pct=("dc_share_pct", "first"), premium_pct=("premium_pct", "mean"), months=("month", "size"))
    qd = qd[qd["months"] == 3].diff().dropna()
    # The sample is the quarter-over-quarter changes the test runs on. Months of prices are how much
    # data feeds each quarter, not the number of observations.
    stats: dict = {"n": int(len(qd)), "n_unit": "quarter-over-quarter changes", "n_quarters": int(len(qd)),
                   "n_months_of_prices": int(len(df)), "n_months": int(len(df)), "min_quarters": MIN_QUARTERS, "conclusive": False}
    if "cards" in premium.columns and len(df):
        cards = premium.loc[premium["vendor"] == "All"].set_index("month")["cards"].reindex(df["month"]).dropna()
        if len(cards):
            stats["basket"] = {"method": "same cards priced in both months of each step, end-of-life cards excluded",
                               "start_month": pd.Timestamp(df["month"].min()).strftime("%Y-%m"),
                               "min_cards": int(cards.min()), "median_cards": int(cards.median()), "max_cards": int(cards.max())}
    if len(qd) >= MIN_QUARTERS and qd["dc_share_pct"].std() > 0:
        fit = sm.OLS(qd["premium_pct"], sm.add_constant(qd["dc_share_pct"])).fit(cov_type="HAC", cov_kwds={"maxlags": 1})
        lo, hi = fit.conf_int().loc["dc_share_pct"]
        stats.update(
            correlation=round(float(qd["dc_share_pct"].corr(qd["premium_pct"])), 2),
            slope_pp_per_pp=round(float(fit.params["dc_share_pct"]), 3),
            slope_ci95=[round(float(lo), 3), round(float(hi), 3)],
            p_value=round(float(fit.pvalues["dc_share_pct"]), 3),
        )
        stats["conclusive"] = bool(stats["p_value"] < 0.05)
    stats["note"] = ("Tested on quarter-over-quarter changes. A significant result means the data is consistent with "
                     "the squeeze story, not that data-center demand caused the price moves.")
    return df, stats
