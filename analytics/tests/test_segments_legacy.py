"""Audit item 01: AMD quarters reported on the old two-segment basis keep both segments."""
import pandas as pd

from analytics import run


def _seg(rows):
    df = pd.DataFrame(rows, columns=["ticker", "calendar_quarter", "segment", "segment_group", "revenue", "revenue_yoy"])
    return df.astype({"revenue": float, "revenue_yoy": float})


AMD = _seg([
    # Q1 2021: old basis only (AMD reported $3,445M)
    ("AMD", "2021-01-01", "Computing and Graphics (legacy)", "legacy", 2100e6, None),
    ("AMD", "2021-01-01", "Enterprise Embedded and Semi-Custom (legacy)", "legacy", 1345e6, None),
    # Q2 2021: both bases filed; the current one is used and the old one never added on top ($3,850M)
    ("AMD", "2021-04-01", "Computing and Graphics (legacy)", "legacy", 2250e6, None),
    ("AMD", "2021-04-01", "Enterprise Embedded and Semi-Custom (legacy)", "legacy", 1600e6, None),
    ("AMD", "2021-04-01", "Client", "client", 1728e6, None),
    ("AMD", "2021-04-01", "Data Center", "data_center", 813e6, None),
    ("AMD", "2021-04-01", "Gaming", "gaming", 1255e6, None),
    ("AMD", "2021-04-01", "Embedded", "other", 54e6, None),
])


def test_old_basis_quarters_keep_both_segments():
    out = run.normalize_segments(AMD, with_legacy=True)
    q1 = out[out.calendar_quarter == pd.Timestamp("2021-01-01")].set_index("segment")["revenue"]
    assert set(q1.index) == {"legacy_cg", "legacy_eesc"}
    assert q1.sum() == 3445e6


def test_bases_never_mix_in_one_quarter():
    out = run.normalize_segments(AMD, with_legacy=True)
    q2 = out[out.calendar_quarter == pd.Timestamp("2021-04-01")]
    assert not q2.segment.str.startswith("legacy").any()
    assert q2.revenue.sum() == 3850e6
    growth = q2.revenue.sum() / 3445e6 - 1
    assert round(growth * 100, 1) == 11.8


def test_unknown_legacy_lines_stay_out():
    seg = _seg([("AMD", "2019-01-01", "Something (legacy)", "legacy", 5e6, None)])
    assert run.normalize_segments(seg, with_legacy=True).empty


def test_models_and_briefing_never_see_old_basis_rows():
    out = run.normalize_segments(AMD)
    assert not out.segment.str.startswith("legacy").any()
