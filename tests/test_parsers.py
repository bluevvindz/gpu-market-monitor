import datetime as dt
import json
from pathlib import Path

import pytest

from gmm.core import SourceError
from gmm.sources import bls, edgar_companyfacts, edgar_segments, keepa, prices, steam_survey

FIX = Path(__file__).parent / "fixtures"


def test_steam_live_page_parses_sections_and_vendor_icons():
    rows = steam_survey.parse_page((FIX / "steam_videocard.html").read_text(), dt.date(2026, 12, 2))
    allv = [r for r in rows if r["section"] == "ALL VIDEO CARDS"]
    assert {r["month"] for r in allv} == {dt.date(2026, m, 1) for m in range(7, 12)}
    rx = [r for r in allv if r["item"] == "AMD Radeon RX 9070 XT" and r["month"] == dt.date(2026, 11, 1)][0]
    assert rx["pct"] == 0.66 and rx["vendor_hint"] == "amd"
    # the change column (+0.01%) must never be read as a month value
    assert all(r["pct"] >= 0 for r in allv)


def test_steam_month_anchoring_across_year_boundary():
    rows = steam_survey.parse_page((FIX / "steam_videocard_2024-01-03.html").read_text(), dt.date(2024, 1, 3))
    assert min(r["month"] for r in rows) == dt.date(2023, 8, 1)
    assert max(r["month"] for r in rows) == dt.date(2023, 12, 1)


def test_steam_anchor_allows_skipped_month_but_rejects_garbage():
    got = steam_survey.anchor_months(["NOV", "DEC", "JAN", "MAR"], dt.date(2025, 5, 1))
    assert got == [dt.date(2024, 11, 1), dt.date(2024, 12, 1), dt.date(2025, 1, 1), dt.date(2025, 3, 1)]
    with pytest.raises(SourceError):
        steam_survey.anchor_months(["JUL", "XYZ"], dt.date(2026, 12, 2))
    with pytest.raises(SourceError):
        steam_survey.anchor_months(["JAN", "DEC"], dt.date(2026, 12, 2))  # 11-month jump


def test_steam_layout_change_is_loud():
    with pytest.raises(SourceError):
        steam_survey.parse_page("<html><body><div id='x'></div></body></html>", dt.date(2026, 12, 2))


def test_companyfacts_flatten_keeps_only_curated_concepts_and_10q_10k():
    cf = json.loads((FIX / "companyfacts.json").read_text())["NVDA"]
    cf["facts"]["us-gaap"]["SomethingElse"] = {"units": {"USD": [{"end": "2025-01-01", "val": 1, "form": "10-Q"}]}}
    cf["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        {"start": "2025-01-01", "end": "2025-03-31", "val": 9, "form": "8-K", "filed": "2025-04-01", "accn": "x"})
    df = edgar_companyfacts.flatten(cf, "NVDA", "2026-01-01T00:00:00")
    assert set(df["concept"]) <= set(edgar_companyfacts.CONCEPTS)
    assert "8-K" not in set(df["form"])
    assert set(df["metric"]) >= {"revenue", "capex", "inventory"}


def test_xbrl_instance_keeps_single_dimension_revenue_and_resolves_units():
    facts = edgar_segments.parse_instance((FIX / "nvda_instance.xml").read_bytes())
    members = {(f["axis"], f["member"]) for f in facts}
    assert ("srt:ProductOrServiceAxis", "nvda:DataCenterMember") in members
    assert (None, None) in members                      # undimensioned total kept for reconciliation
    assert all(f["concept"] != "GrossProfit" for f in facts)
    assert len(facts) == 5                              # the 2-dimension context is dropped
    assert {f["unit"] for f in facts} == {"USD"}


def test_pick_instance_prefers_extracted_inline_xbrl():
    idx = {"directory": {"item": [{"name": "a_cal.xml", "size": "9"}, {"name": "FilingSummary.xml", "size": "9"},
                                  {"name": "nvda-2025_htm.xml", "size": "1"}]}}
    assert edgar_segments.pick_instance(idx) == "nvda-2025_htm.xml"
    old = {"directory": {"item": [{"name": "nvda-20170129.xml", "size": "900"}, {"name": "nvda-20170129_lab.xml", "size": "9000"}]}}
    assert edgar_segments.pick_instance(old) == "nvda-20170129.xml"


def test_yahoo_and_stooq_parsers():
    df = prices.parse_yahoo(json.loads((FIX / "yahoo_chart.json").read_text()), "NVDA")
    assert len(df) == 5 and df["adj_close"].iloc[-1] == 186.0
    st = prices.parse_stooq((FIX / "stooq.csv").read_text(), "NVDA")
    assert list(st["close"]) == [1.5, 1.6]
    with pytest.raises(SourceError):
        prices.parse_stooq("Exceeded the daily hits limit", "NVDA")


def test_bls_parse_skips_annual_and_reports_missing_series():
    df, missing = bls.parse(json.loads((FIX / "bls.json").read_text()), "t")
    assert "CUUR0000SEEE02" in missing
    assert df["period"].str.match(r"M(0[1-9]|1[0-2])$").all()
    with pytest.raises(SourceError):
        bls.parse({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold"]}, "t")


def test_keepa_decode_handles_out_of_stock():
    pts = keepa.decode([0, 49999, 60, -1])
    assert pts[0] == (keepa.KEEPA_EPOCH, 499.99)
    assert pts[1][1] is None


def test_asu_2023_07_segment_facts_with_consolidation_axis_are_kept():
    facts = edgar_segments.parse_instance((FIX / "asu2023_07_snippet.xml").read_bytes())
    assert [(f["axis"], f["member"], f["value"]) for f in facts] == [
        ("us-gaap:StatementBusinessSegmentsAxis", "amd:DataCenterSegmentMember", 4341000000.0)]
