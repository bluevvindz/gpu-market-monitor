"""Phase 2: quarterly segment revenue forecasts with a model ladder and honest backtests.

For every (ticker, segment) series:
  * models: naive, seasonal naive, damped-trend ETS, ARIMA(1,1,0), and for data-center
    segments a driver regression on hyperscaler capex growth;
  * rolling-origin backtest at horizons 1-2, scored by MASE and MAPE;
  * prediction intervals from the empirical distribution of backtest log errors (by horizon),
    with coverage checked out of sample: errors from early origins set the interval,
    later origins test it;
  * the model with the lowest MASE is published, with whether it beats seasonal naive.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing

H = 2
MIN_TRAIN = 12        # preferred first training window, in quarters
MIN_TRAIN_SHORT = 8    # fallback for re-segmented series with little history
MIN_LEN = MIN_TRAIN_SHORT + 2
SHORT_MODELS = ("naive", "seasonal_naive", "ets")  # ARIMA and the driver model need more data
SEASON = 4
QUANTILES = (0.10, 0.50, 0.90)

warnings.filterwarnings("ignore")


# ---------- models: each takes log-revenue history (and capex) and returns H log forecasts ----------

def m_naive(y, **_):
    return np.repeat(y[-1], H)


def m_snaive(y, **_):
    return np.array([y[-SEASON + h] if len(y) >= SEASON else y[-1] for h in range(H)])


def m_ets(y, **_):
    fit = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit()
    return np.asarray(fit.forecast(H))


def m_arima(y, **_):
    fit = ARIMA(y, order=(1, 1, 0), trend="t").fit()
    return np.asarray(fit.forecast(H))


def m_driver(y, capex=None, capex_future=None, **_):
    """dlog(rev) ~ const + dlog(capex) lagged 1q. Future capex from its own ETS (or a scenario)."""
    if capex is None:
        raise ValueError("no capex")
    dy = np.diff(y)
    dc = np.diff(capex)
    X = sm.add_constant(dc[:-1])
    fit = sm.OLS(dy[1:], X).fit()
    if capex_future is None:
        capex_future = m_ets(capex)
    path = np.concatenate([capex, capex_future])
    out, last = [], y[-1]
    for h in range(H):
        idx = len(capex) - 1 + h  # lag-1 capex growth feeding step h
        g = path[idx] - path[idx - 1]
        last = last + fit.params[0] + fit.params[1] * g
        out.append(last)
    return np.array(out)


def driver_beta(y, capex) -> dict:
    dy, dc = np.diff(y), np.diff(capex)
    fit = sm.OLS(dy[1:], sm.add_constant(dc[:-1])).fit(cov_type="HAC", cov_kwds={"maxlags": 2})
    lo, hi = fit.conf_int()[1]
    return {"beta": float(fit.params[1]), "ci95": [float(lo), float(hi)], "n_quarters": int(len(dy) - 1),
            "r2": float(fit.rsquared)}


MODELS = {"naive": m_naive, "seasonal_naive": m_snaive, "ets": m_ets, "arima": m_arima, "capex_driver": m_driver}


# ---------- backtest ----------

def min_train(n: int) -> int:
    return MIN_TRAIN if n >= MIN_TRAIN + 4 else MIN_TRAIN_SHORT


def backtest(y, capex, model) -> pd.DataFrame:
    rows = []
    for origin in range(min_train(len(y)), len(y) - 1):
        hist = y[:origin]
        try:
            fc = MODELS[model](hist, capex=None if capex is None else capex[:origin])
        except Exception:
            continue
        for h in range(H):
            t = origin + h
            if t < len(y):
                rows.append(dict(origin=origin, h=h + 1, log_err=y[t] - fc[h], actual=np.exp(y[t]), fc=np.exp(fc[h])))
    return pd.DataFrame(rows)


def mase_scale(y) -> float:
    lv = np.exp(y)
    d = np.abs(lv[SEASON:] - lv[:-SEASON])
    return float(d.mean()) if len(d) else np.nan


def score(bt: pd.DataFrame, scale: float) -> dict:
    if bt.empty:
        return {"n": 0}
    ae = (bt["actual"] - bt["fc"]).abs()
    return {"n": int(len(bt)), "mase": float(ae.mean() / scale),
            "mape_pct": float((ae / bt["actual"]).mean() * 100)}


def interval_coverage(bt: pd.DataFrame) -> dict:
    """Set 80% intervals from the first half of origins, test coverage on the second half."""
    if bt["origin"].nunique() < 6:
        return {"tested": 0}
    cut = bt["origin"].quantile(0.5)
    early, late = bt[bt["origin"] <= cut], bt[bt["origin"] > cut]
    hits = []
    for h, g in late.groupby("h"):
        e = early[early["h"] == h]["log_err"]
        if len(e) < 3:
            continue
        lo, hi = e.quantile(0.10), e.quantile(0.90)
        hits += list(g["log_err"].between(lo, hi))
    return {"tested": len(hits), "coverage_80_pct": float(np.mean(hits) * 100) if hits else None}


# ---------- main entry ----------

STALE_QUARTERS = 2


def contiguous_tail(g: pd.Series) -> pd.Series:
    """Longest run of consecutive quarters ending at the latest one (a gap would break every model)."""
    idx = g.index
    keep = 1
    while keep < len(idx) and (idx[-keep] - pd.offsets.QuarterBegin(1, startingMonth=1)) == idx[-keep - 1]:
        keep += 1
    return g.iloc[-keep:]


def _series(seg: pd.DataFrame):
    seg = seg.copy()
    seg["calendar_quarter"] = pd.to_datetime(seg["calendar_quarter"])
    latest = seg["calendar_quarter"].max()
    cutoff = latest - pd.offsets.QuarterBegin(STALE_QUARTERS, startingMonth=1)
    for (tk, s), g in seg.groupby(["ticker", "segment"]):
        g = g.groupby("calendar_quarter")["revenue"].sum().sort_index()
        g = contiguous_tail(g[g > 0])
        # Skip series that stop well before the newest data: a "forecast" of a quarter already past is not one.
        if len(g) >= MIN_LEN and g.index[-1] >= cutoff:
            yield tk, s, g


def run(seg: pd.DataFrame, capex: pd.DataFrame) -> dict:
    cap = capex[capex["ticker"] == "TOTAL"].copy()
    cap["calendar_quarter"] = pd.to_datetime(cap["calendar_quarter"])
    cap = cap.set_index("calendar_quarter")["capex"].sort_index()

    ladder, forecasts, history, drivers, backtests = [], [], [], [], []
    for tk, s, g in _series(seg):
        name = f"{tk} {s.replace('_', ' ')}"
        y = np.log(g.values)
        is_dc = "data" in s.lower()
        c = np.log(cap.reindex(g.index).values) if is_dc else None
        if c is not None and np.isnan(c).any():
            c = None
        scale = mase_scale(y)
        results = {}
        short = len(y) < MIN_TRAIN + 4
        for m in MODELS:
            if (m == "capex_driver" and c is None) or (short and m not in SHORT_MODELS):
                continue
            bt = backtest(y, c, m)
            sc = score(bt, scale)
            if sc["n"]:
                results[m] = (sc, bt)
                ladder.append(dict(series=name, ticker=tk, segment=s, model=m, **sc))
        if not results:
            continue
        best = min(results, key=lambda m: results[m][0]["mase"])
        best_bt = results[best][1]
        cov = interval_coverage(best_bt)
        fc = MODELS[best](y, capex=c)
        last_q = g.index[-1]
        for h in range(H):
            errs = best_bt[best_bt["h"] == h + 1]["log_err"]
            qs = {f"p{int(q * 100)}": float(np.exp(fc[h] + errs.quantile(q))) for q in (0.10, 0.90)}
            forecasts.append(dict(series=name, ticker=tk, segment=s, model=best,
                                  calendar_quarter=(last_q + pd.offsets.QuarterBegin(h + 1, startingMonth=1)),
                                  p50=float(np.exp(fc[h])), **qs, h=h + 1))
        for q, v in g.items():
            history.append(dict(series=name, calendar_quarter=q, actual=float(v)))
        sn = results.get("seasonal_naive", (None,))[0]
        backtests.append(dict(series=name, n_quarters=int(len(y)), short_history=bool(short), best_model=best, mase=results[best][0]["mase"],
                              mape_pct=results[best][0]["mape_pct"],
                              beats_seasonal_naive=bool(sn and results[best][0]["mase"] < sn["mase"]), **cov))
        if c is not None and not short:
            drivers.append(dict(series=name, **driver_beta(y, c)))

    if not forecasts:
        return None
    fc_df = pd.DataFrame(forecasts)
    # Bottom-up company totals (segments assumed independent for the interval; stated on the site).
    totals = []
    for (tk, q), g in fc_df[fc_df["segment"] != "total"].groupby(["ticker", "calendar_quarter"]):
        p50 = g["p50"].sum()
        half = float(np.sqrt((((g["p90"] - g["p10"]) / 2) ** 2).sum()))
        totals.append(dict(ticker=tk, calendar_quarter=q, p50=p50, p10=p50 - half, p90=p50 + half))

    capex_fc = np.exp(m_ets(np.log(cap.values)))
    return {
        "forecasts": fc_df,
        "history": pd.DataFrame(history),
        "company_totals": pd.DataFrame(totals),
        "ladder": pd.DataFrame(ladder),
        "backtest_summary": pd.DataFrame(backtests),
        "capex_drivers": pd.DataFrame(drivers),
        "capex_baseline": {"last_quarter": cap.index[-1], "last_value": float(cap.iloc[-1]),
                           "next_two_quarters": [float(v) for v in capex_fc]},
    }


def driver_usable(d) -> bool:
    """A capex driver is only good enough for what-if scenarios if more capex clearly means more revenue.

    If the 95% interval includes zero or the sign is negative, a slider built on it would show
    nonsense (a capex cut raising revenue), so no scenarios are published for that series.
    """
    return bool(d["ci95"][0] > 0)


def scenarios(out: dict, shocks=(-0.30, -0.15, 0.0, 0.15, 0.30), n_sims: int = 4000, seed: int = 7) -> pd.DataFrame:
    """Monte Carlo: next-2-quarter data-center revenue under capex shocks vs baseline capex path."""
    rng = np.random.default_rng(seed)
    rows = []
    fc = out["forecasts"]
    if out["capex_drivers"].empty:
        return pd.DataFrame(rows)
    for _, d in out["capex_drivers"].iterrows():
        if not driver_usable(d):
            continue
        base = fc[(fc["series"] == d["series"])]
        base_sum = base["p50"].sum()
        se = (d["ci95"][1] - d["ci95"][0]) / (2 * 1.96)
        spread = (np.log(base["p90"].sum()) - np.log(base["p10"].sum())) / (2 * 1.2816)
        for s in shocks:
            beta = rng.normal(d["beta"], se, n_sims)
            noise = rng.normal(0, spread, n_sims)
            sims = base_sum * np.exp(beta * np.log1p(s) + noise)
            rows.append(dict(series=d["series"], capex_shock_pct=s * 100,
                             p10=float(np.quantile(sims, 0.1)), p50=float(np.quantile(sims, 0.5)),
                             p90=float(np.quantile(sims, 0.9)), baseline_p50=float(base_sum)))
    return pd.DataFrame(rows)
