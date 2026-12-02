"""Share response to relative price: does AMD gain share when it is cheaper vs NVIDIA?

Model: monthly change in AMD share (pp) on the change in relative price premium
(AMD median premium minus NVIDIA median premium, pp), lagged 0-2 months, HAC errors.
Used by the pricing what-if: projected share change for a given relative price cut.
"""
from __future__ import annotations

import pandas as pd
import statsmodels.api as sm

MIN_OBS = 12


def amd_share_elasticity(share: pd.DataFrame, premium: pd.DataFrame, max_lag: int = 2, exclude_months=()) -> dict:
    s = share[share["vendor"] == "AMD"][["month", "share_pct"]].copy()
    s["month"] = pd.to_datetime(s["month"])
    p = premium.pivot(index="month", columns="vendor", values="premium_pct")
    if not {"AMD", "NVIDIA"} <= set(p.columns):
        return {"available": False, "reason": "missing AMD or NVIDIA prices"}
    rel = (p["AMD"] - p["NVIDIA"]).rename("rel_premium").reset_index()
    df = s.merge(rel, on="month").sort_values("month")
    df["d_share"] = df["share_pct"].diff()
    # A misreported survey month distorts both the change into it and the change out of it.
    bad = df["month"].dt.strftime("%Y-%m").isin(set(exclude_months))
    df.loc[bad | bad.shift(1, fill_value=False), "d_share"] = float("nan")
    df["d_rel"] = df["rel_premium"].diff()
    cols = []
    for k in range(max_lag + 1):
        df[f"d_rel_l{k}"] = df["d_rel"].shift(k)
        cols.append(f"d_rel_l{k}")
    df = df.dropna()
    if len(df) < MIN_OBS:
        return {"available": False, "reason": f"only {len(df)} overlapping months (need {MIN_OBS})", "n_months": int(len(df))}
    fit = sm.OLS(df["d_share"], sm.add_constant(df[cols])).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    # Cumulative effect of a sustained 1pp relative premium change over max_lag months.
    beta = float(fit.params[cols].sum())
    var = float(fit.cov_params().loc[cols, cols].values.sum())
    se = var ** 0.5
    return {
        "available": True, "n_months": int(len(df)),
        "share_pp_per_premium_pp": round(beta, 4),
        "ci95": [round(beta - 1.96 * se, 4), round(beta + 1.96 * se, 4)],
        "r2": round(float(fit.rsquared), 3),
        # The what-if is only meaningful inside the range of price gaps actually seen.
        "observed_rel_premium_range_pp": [round(float(df["rel_premium"].min()), 1), round(float(df["rel_premium"].max()), 1)],
        "observed_monthly_change_range_pp": [round(float(df["d_rel"].min()), 1), round(float(df["d_rel"].max()), 1)],
        "excluded_months": sorted(set(exclude_months)),
        "interpretation": "Change in AMD share (pp) after a sustained 1pp change in AMD's price premium relative to NVIDIA.",
    }
