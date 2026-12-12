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
# Bump when the way forecasts or their ranges are produced changes. The log keeps every version.
METHOD_VERSION = 2
MIN_TRAIN = 12        # preferred first training window, in quarters
MIN_TRAIN_SHORT = 8    # fallback for re-segmented series with little history
MIN_LEN = MIN_TRAIN_SHORT + 2
SHORT_MODELS = ("naive", "seasonal_naive", "repeat_yoy", "ets")  # ARIMA and the driver model need more data
SEASON = 4
QUANTILES = (0.10, 0.50, 0.90)

warnings.filterwarnings("ignore")


# ---------- models: each takes log-revenue history (and capex) and returns H log forecasts ----------

def m_naive(y, **_):
    return np.repeat(y[-1], H)


def m_snaive(y, **_):
    return np.array([y[-SEASON + h] if len(y) >= SEASON else y[-1] for h in range(H)])


def m_yoy(y, **_):
    """Repeat the latest year-over-year growth: the benchmark for a series that is simply compounding."""
    if len(y) <= SEASON:
        return m_naive(y)
    g = y[-1] - y[-1 - SEASON]
    return np.array([y[-SEASON + h] + g for h in range(H)])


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


MODELS = {"naive": m_naive, "seasonal_naive": m_snaive, "repeat_yoy": m_yoy, "ets": m_ets, "arima": m_arima, "capex_driver": m_driver}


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


def procedure_backtest(bts: dict[str, pd.DataFrame], min_known: int = 3) -> pd.DataFrame:
    """Errors of the procedure actually used: at each origin, pick the model with the lowest error
    on the quarters already known at that origin, then use that model's forecast.

    The best model's own backtest error flatters it, because it was chosen after seeing every error."""
    origins = sorted(set().union(*[set(b["origin"]) for b in bts.values()])) if bts else []
    rows = []
    for o in origins:
        pick = procedure_pick(bts, o, min_known)
        if pick not in bts:
            continue
        rows.append(bts[pick][bts[pick]["origin"] == o].assign(model=pick))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["origin", "h", "log_err", "actual", "fc", "model"])


def rolling_coverage(bt: pd.DataFrame, widen: float = 1.0, min_known: int = 4) -> dict:
    """Out-of-sample test of the 80% band: at each origin the band is set only from errors already
    known at that origin (the way the live band is set), then checked against what happened."""
    hits = []
    for o in sorted(bt["origin"].unique()):
        for h, g in bt[bt["origin"] == o].groupby("h"):
            known = bt[(bt["h"] == h) & (bt["origin"] + bt["h"] - 1 < o)]["log_err"]
            if len(known) < min_known:
                continue
            lo, hi = known.quantile(0.10), known.quantile(0.90)
            mid = (lo + hi) / 2
            lo, hi = mid - (mid - lo) * widen, mid + (hi - mid) * widen
            hits += list(g["log_err"].between(lo, hi))
    return {"tested": len(hits), "coverage_80_pct": float(np.mean(hits) * 100) if hits else None}


WIDEN_GRID = (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)
MIN_COVERAGE_TESTS = 12   # fewer out-of-sample tests than this cannot calibrate a range
MIN_GAIN = 0.10            # a model must beat naive by this much, relatively, or naive is published


def calibrate_band(bt: pd.DataFrame) -> dict:
    """Widen the band until it would have caught at least 80% of past outcomes out of sample.

    With fewer than MIN_COVERAGE_TESTS tests no range can be trusted, and the caller publishes nothing.
    The factor is chosen on the same backtest it is scored on, so the widened coverage is a floor
    we aimed for, not an independent result; `coverage_80_pct` stays the unwidened, honest figure."""
    base = rolling_coverage(bt)
    out = {**base, "band_widen_factor": 1.0, "band_method": "past errors", "band_widening_in_sample": False,
           "coverage_after_widening_holdout_pct": None, "holdout_tests": 0}
    if base["tested"] < MIN_COVERAGE_TESTS:
        return {**out, "band_method": "not enough history to test a range"}
    if base["coverage_80_pct"] >= 80:
        return out
    for k in WIDEN_GRID[1:]:
        c = rolling_coverage(bt, widen=k)
        if c["coverage_80_pct"] >= 80 or k == WIDEN_GRID[-1]:
            return {**out, "band_widen_factor": k, "coverage_after_widening_pct": c["coverage_80_pct"],
                    "band_widening_in_sample": True, **holdout_coverage(bt),
                    "band_method": f"past errors, widened {k:g}x because the plain band caught too few outcomes"}
    return out


def holdout_coverage(bt: pd.DataFrame) -> dict:
    """An honest check on the widening: choose the factor on the earlier half of the backtest origins,
    then count how often the widened band caught the outcome on the later half, which played no part
    in the choice."""
    origins = sorted(bt["origin"].unique())
    cut = origins[len(origins) // 2] if len(origins) >= 4 else None
    if cut is None:
        return {"coverage_after_widening_holdout_pct": None, "holdout_tests": 0}
    early, k = bt[bt["origin"] < cut], WIDEN_GRID[-1]
    for cand in WIDEN_GRID:
        if (rolling_coverage(early, widen=cand)["coverage_80_pct"] or 0) >= 80:
            k = cand
            break
    full, first = rolling_coverage(bt, widen=k), rolling_coverage(early, widen=k)
    n = full["tested"] - first["tested"]
    if n <= 0:
        return {"coverage_after_widening_holdout_pct": None, "holdout_tests": 0}
    hits = full["coverage_80_pct"] / 100 * full["tested"] - (first["coverage_80_pct"] or 0) / 100 * first["tested"]
    return {"coverage_after_widening_holdout_pct": float(hits / n * 100), "holdout_tests": int(n), "holdout_widen_factor": k}


def procedure_pick(bts: dict[str, pd.DataFrame], origin: int, min_known: int = 3) -> str:
    """The model the procedure picks at `origin`: lowest error on quarters already known then."""
    known = {m: b[b["origin"] + b["h"] - 1 < origin] for m, b in bts.items()}
    known = {m: (k["actual"] - k["fc"]).abs().mean() for m, k in known.items() if len(k) >= min_known}
    return min(known, key=known.get) if known else "naive"


def _mape(bt: pd.DataFrame) -> float | None:
    return float(((bt["actual"] - bt["fc"]).abs() / bt["actual"]).mean() * 100) if len(bt) else None


def guidance_scores(co: pd.DataFrame, releases: pd.DataFrame | None) -> pd.DataFrame:
    """How close each company's own revenue guidance came, per quarter.

    A release reporting one quarter guides the next; the guided midpoint is compared with what
    the company then reported. This is the bar a revenue forecast has to clear to be useful."""
    cols = ["ticker", "calendar_quarter", "guide_low", "guide_mid", "guide_high", "actual", "ape_pct", "inside_range"]
    need = {"ticker", "calendar_quarter", "guide_low_usd", "guide_high_usd", "filed"}
    if releases is None or not len(releases) or not need <= set(releases.columns):
        return pd.DataFrame(columns=cols)
    r = releases[releases["guide_low_usd"].notna() & releases["guide_high_usd"].notna()].copy()
    r["calendar_quarter"] = pd.to_datetime(r["calendar_quarter"]) + pd.offsets.QuarterBegin(1, startingMonth=1)
    r = r.sort_values("filed").drop_duplicates(["ticker", "calendar_quarter"], keep="first")
    a = co[co["revenue"].notna()].assign(calendar_quarter=lambda d: pd.to_datetime(d["calendar_quarter"]))
    # Guidance given as a sequential % was turned into dollars from the release's rounded revenue
    # ("$1.57 billion"). Re-base it on the exact filed revenue of that quarter, so a floor of +8% on
    # $1,574M is $1,699.9M, not $1,695.6M (audit 10).
    if "parse_note" in r.columns and "revenue_usd" in r.columns:
        prev = a.assign(calendar_quarter=a["calendar_quarter"] + pd.offsets.QuarterBegin(1, startingMonth=1))
        r = r.merge(prev[["ticker", "calendar_quarter", "revenue"]].rename(columns={"revenue": "prior_exact"}),
                    on=["ticker", "calendar_quarter"], how="left")
        seq = r["parse_note"].fillna("").str.contains("sequential %") & r["prior_exact"].notna() & (r["revenue_usd"] > 0)
        for c in ("guide_low_usd", "guide_high_usd"):
            r.loc[seq, c] = r.loc[seq, c] / r.loc[seq, "revenue_usd"] * r.loc[seq, "prior_exact"]
    m = r.merge(a[["ticker", "calendar_quarter", "revenue"]], on=["ticker", "calendar_quarter"], how="left")
    m = m.assign(guide_low=m["guide_low_usd"], guide_high=m["guide_high_usd"],
                 guide_mid=(m["guide_low_usd"] + m["guide_high_usd"]) / 2, actual=m["revenue"])
    m["ape_pct"] = (m["guide_mid"] - m["actual"]).abs() / m["actual"] * 100
    m["inside_range"] = np.where(m["actual"].notna(), (m["actual"] >= m["guide_low"]) & (m["actual"] <= m["guide_high"]), None)
    return m[cols].sort_values(["ticker", "calendar_quarter"]).reset_index(drop=True)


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

    ladder, forecasts, history, drivers, backtests, horizon_errors = [], [], [], [], [], {}
    backtest_rows = []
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
        bts = {m: r[1] for m, r in results.items()}
        proc = procedure_backtest(bts)
        # Every backtest forecast next to what happened, so anyone can recompute the scores.
        for m, b in {**bts, "procedure": proc}.items():
            if len(b):
                backtest_rows.append(pd.DataFrame({
                    "series": name, "model": m, "picked_model": b["model"] if "model" in b.columns else m,
                    "made_after_quarter": [g.index[int(o) - 1] for o in b["origin"]],
                    "calendar_quarter": [g.index[int(t)] for t in b["origin"] + b["h"] - 1],
                    "quarters_ahead": b["h"].astype(int), "forecast": b["fc"], "actual": b["actual"],
                    "abs_pct_error": (b["fc"] - b["actual"]).abs() / b["actual"] * 100}))
        # Compare like with like: the procedure and naive on the same origins.
        naive_same = bts["naive"][bts["naive"]["origin"].isin(proc["origin"])] if "naive" in bts else pd.DataFrame()
        proc_mape, naive_mape = _mape(proc), (_mape(naive_same) if len(naive_same) else None)
        # A small edge over naive on a few dozen quarters is noise: require a clear relative gain.
        beats_naive = bool(proc_mape is not None and naive_mape is not None and proc_mape < (1 - MIN_GAIN) * naive_mape)
        # What the procedure picks now, with every backtest quarter known.
        selected = procedure_pick(bts, len(y))
        best = selected if beats_naive or "naive" not in results else "naive"
        best_bt = results[best][1]
        cov = calibrate_band(best_bt)
        published = cov["tested"] >= MIN_COVERAGE_TESTS
        k = cov["band_widen_factor"]
        fc = MODELS[best](y, capex=c)
        last_q = g.index[-1]
        h_err = {}
        for h in range(H):
            # Always the procedure's own forecasts, as made at each origin: never the full-sample winner's
            # backtest swapped in, which was picked after seeing every error (audit 16).
            sub = proc[proc["h"] == h + 1]
            empty = pd.DataFrame(columns=["origin", "h", "actual", "fc"])
            yoy = bts.get("repeat_yoy", empty)
            yoy = yoy[(yoy["h"] == h + 1) & yoy["origin"].isin(sub["origin"])]
            nv = bts.get("naive", empty)
            nv = nv[(nv["h"] == h + 1) & nv["origin"].isin(sub["origin"])]
            when = lambda b: b.assign(calendar_quarter=[g.index[int(t)] for t in b["origin"] + b["h"] - 1])[["calendar_quarter", "actual", "fc"]]
            h_err[h + 1] = dict(mape_pct=_mape(sub), repeat_yoy_mape_pct=_mape(yoy), naive_mape_pct=_mape(nv),
                                errors=when(sub), naive_errors=when(nv))
            if not published:  # no testable range: publish neither a range nor a number
                continue
            errs = best_bt[best_bt["h"] == h + 1]["log_err"]
            lo, hi = errs.quantile(0.10), errs.quantile(0.90)
            mid = (lo + hi) / 2
            qs = {"p10": float(np.exp(fc[h] + mid - (mid - lo) * k)), "p90": float(np.exp(fc[h] + mid + (hi - mid) * k))}
            forecasts.append(dict(series=name, ticker=tk, segment=s, model=best,
                                  calendar_quarter=(last_q + pd.offsets.QuarterBegin(h + 1, startingMonth=1)),
                                  p50=float(np.exp(fc[h])), **qs, h=h + 1))
        horizon_errors[name] = h_err
        for q, v in g.items():
            history.append(dict(series=name, calendar_quarter=q, actual=float(v)))
        sn = results.get("seasonal_naive", (None,))[0]
        backtests.append(dict(series=name, n_quarters=int(len(y)), short_history=bool(short), best_model=best,
                              selected_model=selected, published=bool(published),
                              not_published_reason=None if published else
                              f"only {cov['tested']} out-of-sample tests of the range; {MIN_COVERAGE_TESTS} are needed before a forecast is published",
                              mase=results[best][0]["mase"],
                              mape_pct=results[best][0]["mape_pct"],
                              naive_mape_pct=results["naive"][0]["mape_pct"] if "naive" in results else None,
                              repeat_yoy_mape_pct=results["repeat_yoy"][0]["mape_pct"] if "repeat_yoy" in results else None,
                              procedure_mape_pct=proc_mape, naive_same_quarters_mape_pct=naive_mape,
                              h1_mape_pct=h_err[1]["mape_pct"], h2_mape_pct=h_err.get(2, {}).get("mape_pct"),
                              h2_repeat_yoy_mape_pct=h_err.get(2, {}).get("repeat_yoy_mape_pct"),
                              n_procedure=int(len(proc)), beats_naive=beats_naive, min_gain_pct=MIN_GAIN * 100,
                              # How close the call was: the error the procedure had to beat, and by how much it did.
                              gate_threshold_mape_pct=None if naive_mape is None else (1 - MIN_GAIN) * naive_mape,
                              gate_margin_pts=None if naive_mape is None or proc_mape is None else (1 - MIN_GAIN) * naive_mape - proc_mape,
                              beats_seasonal_naive=bool(sn and results[best][0]["mase"] < sn["mase"]), **cov))
        if c is not None and not short:
            drivers.append(dict(series=name, **driver_beta(y, c)))

    if not backtests:
        return None
    fc_df = pd.DataFrame(forecasts, columns=["series", "ticker", "segment", "model", "calendar_quarter", "p50", "p10", "p90", "h"])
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
        "horizon_errors": horizon_errors,
        "backtest_rows": pd.concat(backtest_rows, ignore_index=True) if backtest_rows else pd.DataFrame(),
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
        base = fc[(fc["series"] == d["series"])] if len(fc) else fc
        # No published forecast for this series means no baseline to shock: publish no scenario
        # rather than one built on an empty sum.
        if len(base) < H or not (base["p50"] > 0).all():
            continue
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
