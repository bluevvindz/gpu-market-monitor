"""Audit 23: an unadjusted close never becomes an adjusted close, and a fallback never overwrites."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from gmm.sources import prices

FIX = Path(__file__).parent / "fixtures"


def test_stooq_close_is_not_an_adjusted_close():
    st = prices.parse_stooq((FIX / "stooq.csv").read_text(), "NVDA")
    assert st["adj_close"].isna().all() and st["close"].notna().all()


def test_yahoo_without_adjusted_series_leaves_it_empty():
    p = json.loads((FIX / "yahoo_chart.json").read_text())
    p["chart"]["result"][0]["indicators"].pop("adjclose", None)
    assert prices.parse_yahoo(p, "NVDA")["adj_close"].isna().all()


class _Resp:
    def __init__(self, text=None, js=None):
        self.text, self._js = text, js

    def json(self):
        return self._js


class _Http:
    """Yahoo fails, Stooq answers."""
    def get(self, url, **kw):
        if "yahoo" in url:
            raise RuntimeError("blocked")
        return _Resp(text=(FIX / "stooq.csv").read_text())


def test_stooq_fallback_only_fills_days_yahoo_never_gave(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "raw_dir", lambda name: tmp_path)
    monkeypatch.setattr(prices, "read_csv_config", lambda f: [{"ticker": "NVDA"}])
    st = prices.parse_stooq((FIX / "stooq.csv").read_text(), "NVDA")
    first = st["date"].iloc[0]
    yahoo = pd.DataFrame([{"ticker": "NVDA", "date": first, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                           "adj_close": 0.9, "volume": 1, "provider": "yahoo", "fetched_at": "t"}])
    yahoo.to_parquet(tmp_path / "NVDA.parquet", index=False)
    prices.run({}, _Http())
    out = pd.read_parquet(tmp_path / "NVDA.parquet")
    kept = out[out["date"].astype(str) == str(first)].iloc[0]
    assert kept["provider"] == "yahoo" and kept["adj_close"] == 0.9
    assert (out.loc[out["provider"] == "stooq", "adj_close"].isna()).all()


def test_event_study_holds_a_window_with_a_missing_adjusted_close():
    from analytics import event_study
    days = pd.bdate_range("2025-01-01", "2026-12-01")
    rng = np.random.default_rng(1)
    px = pd.DataFrame({"trade_date": np.tile(days, 2), "ticker": ["NVDA"] * len(days) + ["SOXX"] * len(days),
                       "adj_close": np.concatenate([100 * np.exp(np.cumsum(rng.normal(0, .02, len(days)))),
                                                    100 * np.exp(np.cumsum(rng.normal(0, .015, len(days))))])})
    ret = event_study.returns(px)
    assert event_study.study(ret, "NVDA", pd.Timestamp("2026-11-03").date()) is not None
    gap = px.copy()
    gap.loc[(gap["ticker"] == "NVDA") & (gap["trade_date"] == pd.Timestamp("2026-11-05")), "adj_close"] = np.nan
    assert event_study.study(event_study.returns(gap), "NVDA", pd.Timestamp("2026-11-03").date()) is None
