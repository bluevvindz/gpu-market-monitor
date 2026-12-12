"""AI squeeze index: does data-center demand line up with gaming GPU price premiums?

Exploratory. Reports a correlation and an OLS slope with HAC (Newey-West) and plain OLS errors.
A verdict needs both to agree and has to survive dropping any single quarter; otherwise the
result is reported as no detectable link.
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
    keep = ["month", "premium_pct"] + (["segment"] if "segment" in premium.columns else [])
    prem = premium[premium["vendor"] == "All"][keep]
    if "segment" not in prem.columns:
        prem = prem.assign(segment=1)
    df = dc.merge(prem, on="month", how="inner").sort_values("month")
    qd = quarterly_changes(df)
    # The sample is the quarter-over-quarter changes the test runs on. Months of prices are how much
    # data feeds each quarter, not the number of observations.
    stats: dict = {"n": int(len(qd)), "n_unit": "quarter-over-quarter changes", "n_quarters": int(len(qd)),
                   "n_months_of_prices": int(len(df)), "n_months": int(len(df)), "min_quarters": MIN_QUARTERS,
                   "conclusive": False, "robust": None}
    if len(df):
        stats["last_month"] = pd.Timestamp(df["month"].max()).strftime("%Y-%m")
        stats["segments"] = int(df["segment"].nunique())
    if "cards" in premium.columns and len(df):
        cards = premium.loc[premium["vendor"] == "All"].set_index("month")["cards"].reindex(df["month"]).dropna()
        if len(cards):
            stats["basket"] = {"method": "same cards priced in both months of each step, end-of-life cards excluded; "
                                         "a card counts only in steps where its price was recorded changing",
                               "start_month": pd.Timestamp(df["month"].min()).strftime("%Y-%m"),
                               "min_cards": int(cards.min()), "median_cards": int(cards.median()), "max_cards": int(cards.max())}
    if len(qd) >= MIN_QUARTERS and qd["dc_share_pct"].std() > 0:
        hac, ols = _fit(qd, "HAC"), _fit(qd, "nonrobust")
        lo, hi = hac.conf_int().loc["dc_share_pct"]
        stats.update(
            correlation=round(float(qd["dc_share_pct"].corr(qd["premium_pct"])), 2),
            slope_pp_per_pp=round(float(hac.params["dc_share_pct"]), 3),
            slope_ci95=[round(float(lo), 3), round(float(hi), 3)],
            p_value=round(float(hac.pvalues["dc_share_pct"]), 3),
            p_value_ols=round(float(ols.pvalues["dc_share_pct"]), 3),
        )
        # Leave-one-out: refit without each quarter in turn. A verdict that any one quarter can flip is not
        # a verdict: every refit must agree with the full fit on Newey-West significance, plain-OLS
        # significance and the slope's sign, all on unrounded p-values (audit 11). The quarter whose
        # removal moves the Newey-West p-value most is still reported.
        p_hac, p_ols, slope = float(hac.pvalues["dc_share_pct"]), float(ols.pvalues["dc_share_pct"]), float(hac.params["dc_share_pct"])
        loo = []
        for i in qd.index:
            r = qd.drop(index=i)
            if r["dc_share_pct"].std() > 0:
                f, fo = _fit(r, "HAC"), _fit(r, "nonrobust")
                loo.append((str(i), float(f.params["dc_share_pct"]), float(f.pvalues["dc_share_pct"]), float(fo.pvalues["dc_share_pct"])))
        hac_sig, ols_sig = p_hac < 0.05, p_ols < 0.05
        if loo:
            # For a significant fit, the quarter whose removal weakens it most; otherwise the one that strengthens it most.
            worst = max(loo, key=lambda t: t[2]) if hac_sig else min(loo, key=lambda t: t[2])
            stats["most_influential_quarter"] = worst[0]
            stats["slope_without_it"] = round(worst[1], 3)
            stats["p_value_without_it"] = round(worst[2], 3)
            flips = [q for q, b, ph, po in loo if (ph < 0.05) != hac_sig or (po < 0.05) != ols_sig or (b > 0) != (slope > 0)]
            stats["loo_flips"] = flips
            stats["robust"] = not flips
        sig = hac_sig and ols_sig
        stats["conclusive"] = bool(sig and stats["robust"])
    stats["note"] = ("Tested on quarter-over-quarter changes. A verdict needs p < 0.05 with both Newey-West and plain "
                     "errors and must survive dropping any one quarter. Even then it would show an association, not "
                     "that data-center demand caused the price moves.")
    return df, stats


def quarterly_changes(df: pd.DataFrame) -> pd.DataFrame:
    """Quarter-over-quarter changes, only between adjacent quarters whose three months all sit in
    the same unbroken stretch of the price chain. Indexed by the later quarter ("2025Q1")."""
    if df.empty:
        return pd.DataFrame(columns=["dc_share_pct", "premium_pct"])
    q = df.assign(quarter=pd.to_datetime(df["month"]).dt.to_period("Q")).groupby("quarter").agg(
        dc_share_pct=("dc_share_pct", "first"), premium_pct=("premium_pct", "mean"),
        months=("month", "size"), segment=("segment", "first"), segments=("segment", "nunique"))
    q = q[(q["months"] == 3) & (q["segments"] == 1)]
    d = q[["dc_share_pct", "premium_pct"]].diff()
    idx, segs = list(q.index), list(q["segment"])
    adjacent = [i > 0 and (idx[i] - idx[i - 1]).n == 1 and segs[i] == segs[i - 1] for i in range(len(idx))]
    d = d[adjacent]
    d.index = d.index.astype(str)
    return d


def _fit(qd: pd.DataFrame, cov: str):
    x = sm.add_constant(qd["dc_share_pct"])
    if cov == "HAC":
        return sm.OLS(qd["premium_pct"], x).fit(cov_type="HAC", cov_kwds={"maxlags": 1})
    return sm.OLS(qd["premium_pct"], x).fit()
