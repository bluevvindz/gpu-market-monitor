"""Audit 16: the one-quarter-ahead score is the procedure's own, and past picks don't move."""
import numpy as np
import pandas as pd

from analytics import forecast, run


def _series(n=40, seed=3):
    rng = np.random.default_rng(seed)
    q = pd.date_range("2012-01-01", periods=n, freq="QS")
    rev = 1e9 * np.exp(np.cumsum(rng.normal(0.01, 0.08, n)))
    seg = pd.DataFrame({"ticker": "INTC", "segment": "total", "calendar_quarter": q, "revenue": rev})
    capex = pd.DataFrame({"ticker": "TOTAL", "calendar_quarter": q, "capex": 5e10 * (1 + 0.03 * np.arange(n))})
    return seg, capex


def test_h1_errors_are_the_procedure_even_when_it_loses_to_naive():
    seg, capex = _series()
    out = forecast.run(seg, capex)
    s = out["backtest_summary"].iloc[0]
    h1 = out["horizon_errors"]["INTC total"][1]
    # Recompute the procedure's h=1 MAPE from scratch and compare.
    y = np.log(seg["revenue"].values)
    bts = {m: forecast.backtest(y, None, m) for m in forecast.MODELS if m != "capex_driver"}
    p = forecast.procedure_backtest({m: b for m, b in bts.items() if len(b)})
    p1 = p[p["h"] == 1]
    expect = float(((p1["actual"] - p1["fc"]).abs() / p1["actual"]).mean() * 100)
    assert abs(h1["mape_pct"] - expect) < 1e-6
    assert abs(s["h1_mape_pct"] - expect) < 1e-6
    # naive on exactly the same quarters is kept beside it
    assert len(h1["naive_errors"]) == len(h1["errors"])
    assert list(h1["naive_errors"]["calendar_quarter"]) == list(h1["errors"]["calendar_quarter"])


def test_appending_quarters_leaves_past_picks_unchanged():
    seg, capex = _series(44)
    y = np.log(seg["revenue"].values)
    short = {m: forecast.backtest(y[:36], None, m) for m in ("naive", "seasonal_naive", "repeat_yoy", "ets")}
    long = {m: forecast.backtest(y, None, m) for m in ("naive", "seasonal_naive", "repeat_yoy", "ets")}
    for o in sorted(set(short["naive"]["origin"])):
        assert forecast.procedure_pick(short, o) == forecast.procedure_pick(long, o)


def test_guidance_comparison_carries_naive_on_the_same_quarters():
    q = pd.date_range("2025-01-01", periods=6, freq="QS")
    fc = pd.DataFrame(columns=["series", "ticker", "segment", "model", "calendar_quarter", "p50", "p10", "p90", "h"])
    summary = pd.DataFrame([{"series": "AMD total", "published": False, "not_published_reason": None, "beats_naive": False}])
    ours = pd.DataFrame({"calendar_quarter": q, "actual": 100.0, "fc": 88.0})
    naive = pd.DataFrame({"calendar_quarter": q, "actual": 100.0, "fc": 95.0})
    out = {"forecasts": fc, "backtest_summary": summary,
           "horizon_errors": {"AMD total": {1: {"errors": ours, "naive_errors": naive}}}}
    g = pd.DataFrame({"ticker": "AMD", "calendar_quarter": q, "guide_low": 97.0, "guide_mid": 99.0, "guide_high": 101.0,
                      "actual": 100.0, "ape_pct": 1.0, "inside_range": True})
    _, summ, _ = run.apply_guidance(out, g, required=True)
    r = summ.iloc[0]
    assert round(r["h1_same_quarters_mape_pct"], 6) == 12.0
    assert round(r["naive_h1_same_quarters_mape_pct"], 6) == 5.0
    assert r["guidance_same_quarters_mape_pct"] == 1.0
