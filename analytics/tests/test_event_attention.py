"""Audit 17: news-cycle length from Wikipedia views."""
import pandas as pd

from analytics import events


def _pv(art, views_by_day):
    return pd.DataFrame([{"article": art, "date": pd.Timestamp(d), "views": v} for d, v in views_by_day.items()])


def _series(peak_days, base=1000, drop=()):
    days = pd.date_range("2026-09-25", "2026-11-24")
    v = {d: base for d in days}
    v.update({pd.Timestamp(d): x for d, x in peak_days.items()})
    for d in drop:
        v.pop(pd.Timestamp(d))
    return v


def test_peak_under_the_bar_is_zero_days(monkeypatch):
    art = "AMD"
    monkeypatch.setattr(events, "WIKI", {"AMD": [art]})
    a = events.attention(_pv(art, _series({"2026-11-04": 1694}, base=1370)), ["AMD"], "2026-11-03")
    assert a["elevated_days"] == 0 and a["elevated_from"] is None and a["elevated_to"] is None and not a["ongoing"]
    assert a["peak"] == 1694 and a["peak_window"] == "day -1 to day +3"


def test_exactly_three_times_counts_and_a_missing_day_ends_the_run(monkeypatch):
    art = "AMD"
    monkeypatch.setattr(events, "WIKI", {"AMD": [art]})
    peak = {"2026-11-03": 5000, "2026-11-04": 3000, "2026-11-05": 3500, "2026-11-07": 4000}
    a = events.attention(_pv(art, _series(peak)), ["AMD"], "2026-11-03")
    assert a["elevated_days"] == 3 and a["elevated_to"] == "2026-11-05"
    # Nov 6 missing: the run stops at Nov 5 even though Nov 7 is high
    peak2 = {"2026-11-03": 5000, "2026-11-04": 3000, "2026-11-05": 3500, "2026-11-07": 4000}
    a2 = events.attention(_pv(art, _series({**peak2, "2026-11-06": 3200}, drop=["2026-11-05"])), ["AMD"], "2026-11-03")
    assert a2["elevated_to"] == "2026-11-04" and a2["elevated_days"] == 2
