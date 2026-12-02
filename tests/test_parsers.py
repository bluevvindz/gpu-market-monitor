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


def test_keepa_buy_box_triples_include_shipping():
    pts = keepa.decode([0, 49999, 500, 60, -1, 0], stride=3)
    assert pts[0] == (keepa.KEEPA_EPOCH, 504.99)
    assert pts[1][1] is None


@pytest.mark.parametrize("model,variant,title,ok", [
    ("NVIDIA GeForce RTX 5070", "12GB", "ASUS TUF Gaming GeForce RTX 5070 12GB GDDR7 OC Edition Gaming Graphics Card", True),
    ("NVIDIA GeForce RTX 5070", "12GB", "ASUS TUF Gaming GeForce RTX 5070 Ti 16GB GDDR7 Graphics Card", False),
    ("NVIDIA GeForce RTX 5060 Ti", "8GB", "GIGABYTE GeForce RTX 5060 Ti WINDFORCE OC 16G Graphics Card, 16GB GDDR7", False),
    ("AMD Radeon RX 7900 XT", "20GB", "XFX Speedster MERC310 AMD Radeon RX 7900XTX 24GB GDDR6 Graphics Card", False),
    ("AMD Radeon RX 9070", "16GB", "Sapphire PULSE AMD Radeon RX 9070 Gaming Graphics Card with 16GB GDDR6", True),
    ("NVIDIA GeForce RTX 4070", "12GB", "Skytech Gaming PC Desktop Ryzen 7 7700 RTX 4070 12GB GDDR6X", False),
    ("Intel Arc A770", "8GB", "ASRock Intel Arc A770 Phantom Gaming 16GB OC GDDR6 Graphics Card", False),
])
def test_keepa_title_matching(model, variant, title, ok):
    assert keepa.title_matches(title, keepa.model_pattern(model, variant)) is ok


def test_keepa_run_discovers_listings_and_keeps_data_private(tmp_path, monkeypatch):
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GMM_PRIVATE_DIR", str(tmp_path / "private"))
    monkeypatch.setenv("KEEPA_API_KEY", "test")
    monkeypatch.setattr(keepa, "read_csv_config", lambda name: {
        "gpu_catalog.csv": [{"gpu_model": "NVIDIA GeForce RTX 5070", "variant": "12GB", "vendor": "NVIDIA"}],
        "keepa_asins.csv": [], "retail_controls.csv": []}[name])

    class R:
        def __init__(self, j, code=200):
            self._j, self.status_code = j, code

        def json(self):
            return self._j

    class FakeHttp:
        def get(self, url, params=None, **kw):
            if url.endswith("/token"):
                return R({"tokensLeft": 1200, "refillRate": 20})
            if url.endswith("/search"):
                return R({"tokensLeft": 1190, "tokensConsumed": 10, "products": [
                    {"asin": "B0GOOD", "title": "MSI GeForce RTX 5070 12G Gaming Graphics Card 12GB GDDR7",
                     "categories": [284822]},
                    {"asin": "B0TI", "title": "MSI GeForce RTX 5070 Ti 16G Graphics Card", "categories": [284822]}]})
            assert params["asin"] == "B0GOOD"
            return R({"tokensLeft": 1187, "tokensConsumed": 3, "products": [
                {"asin": "B0GOOD", "title": "MSI ...", "brand": "MSI",
                 "csv": [[7000000, 54999], [7000000, 52999]] + [None] * 16 + [[7000000, 53999, 0]]}]})

    res = keepa.run({"domain": 1}, FakeHttp())
    assert res.detail["listings"] == 1 and res.detail["tokens_used"] == 13
    assert list((tmp_path / "private" / "raw" / "keepa_prices").glob("*.parquet"))
    assert not (tmp_path / "data" / "raw" / "keepa_prices").exists()


def test_keepa_fetches_stalest_listings_first(tmp_path, monkeypatch):
    import pandas as pd

    from gmm.sources import keepa
    monkeypatch.setattr(keepa, "raw_dir", lambda table: tmp_path)
    assert keepa.least_recently_fetched_first(["B", "A"]) == ["B", "A"]  # no history yet: keep order
    pd.DataFrame({"asin": ["A", "B", "A"], "fetched_at": ["2026-12-01T00", "2026-11-30T00", "2026-12-02T00"]}
                 ).to_parquet(tmp_path / "keepa_prices.parquet")
    assert keepa.least_recently_fetched_first(["A", "B", "C"]) == ["C", "B", "A"]


@pytest.mark.parametrize("title,ok", [
    ("CORSAIR VENGEANCE RGB DDR5 RAM 32GB (2x16GB) 6000MHz CL30 Desktop Memory", True),
    ("G.SKILL Trident Z5 RGB Series 32GB (2 x 16GB) DDR5 6000 CL36 Desktop Memory", True),
    ("Crucial 32GB Kit (2x16GB) DDR5 5600MHz Laptop Memory SODIMM", False),   # wrong speed and laptop
    ("Kingston FURY Beast 64GB (2x32GB) DDR5 6000MT/s Desktop Memory", False),  # other kit size
    ("CORSAIR VENGEANCE DDR5 32GB (2x16GB) 6000MHz SO-DIMM Laptop", False),
])
def test_memory_kit_title_matching(title, ok):
    import re

    from gmm.core import read_csv_config
    kit = next(k for k in read_csv_config("retail_controls.csv") if k["product"].startswith("DDR5-6000 32GB"))
    hit = bool(re.compile(kit["title_regex"], re.I).search(title)) and not keepa.NOT_A_RETAIL_CONTROL.search(title)
    assert hit is ok


@pytest.mark.parametrize("product,title,ok", [
    ("AMD Ryzen 7 9800X3D", "AMD Ryzen™ 7 9800X3D 8-Core, 16-Thread Desktop Processor", True),
    ("AMD Ryzen 5 9600X", "AMD Ryzen 5 9600X3D 6-Core Desktop Processor", False),  # different chip
    ("AMD Ryzen 7 9800X3D", "AMD Ryzen 7 9800X3D CPU + ASUS B650 Motherboard Bundle", False),
    ("Intel Core Ultra 7 265K", "Intel® Core™ Ultra 7 Desktop Processor 265K - 20 cores", True),
    ("Intel Core Ultra 7 265K", "Intel® Core™ Ultra 7 Desktop Processor 265KF - 20 cores", False),  # KF is another SKU
    ("Intel Core i5-14600K", "Intel Core i5-14600K Desktop Processor 14 cores", True),
    ("Intel Core Ultra 7 265K", "Lenovo IdeaCentre Tower Desktop Computer • 20-core Intel Ultra 7 265K Processor", False),
])
def test_cpu_control_title_matching(product, title, ok):
    import re

    from gmm.core import read_csv_config
    row = next(k for k in read_csv_config("retail_controls.csv") if k["product"] == product)
    hit = bool(re.compile(row["title_regex"], re.I).search(title)) and not keepa.NOT_A_RETAIL_CONTROL.search(title)
    assert hit is ok


def test_licensing_guard_removes_raw_keepa_and_retired_files(tmp_path):
    import json

    import pandas as pd

    from gmm.licensing import scrub_public
    v1 = tmp_path / "v1"
    (v1 / "display").mkdir(parents=True)
    (v1 / "gpu_prices_daily.csv").write_text("price_date,gpu_model\n")  # retired name: always removed
    (v1 / "leak.csv").write_text("price_date,ASIN,price_usd\n")
    pd.DataFrame({"buy_box_price_usd": [1.0]}).to_parquet(v1 / "leak.parquet")
    (v1 / "analytics").mkdir()
    (v1 / "analytics" / "nested.json").write_text(json.dumps({"data": [{"rows": [{"asin": "B0"}]}]}))
    ok = {"latest": [{"gpu_model": "RTX 5090", "median_price_usd": 2400}]}
    (v1 / "display" / "gpu_street_prices.json").write_text(json.dumps(ok))
    (v1 / "analytics" / "share_vendor.json").write_text(json.dumps([{"vendor": "AMD"}]))
    bad = scrub_public(tmp_path)
    assert sorted(b.split(":")[0] for b in bad) == ["v1/analytics/nested.json", "v1/display/gpu_street_prices.json",
                                                   "v1/leak.csv", "v1/leak.parquet"]
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["share_vendor.json"]


def test_display_only_files_are_held_privately(tmp_path):
    from gmm.licensing import SITE_DISPLAY, hold_display_only, scrub_public
    pub, priv = tmp_path / "public", tmp_path / "private"
    (pub / "v1" / "analytics").mkdir(parents=True)
    (pub / "v1" / "analytics" / "prices_weekly.json").write_text("[]")
    (pub / "v1" / "analytics" / "share_vendor.json").write_text("[]")
    assert hold_display_only(pub, priv) == ["v1/analytics/prices_weekly.json"]
    assert (priv / SITE_DISPLAY / "v1" / "analytics" / "prices_weekly.json").read_text() == "[]"
    assert scrub_public(pub) == []
    assert [p.name for p in pub.rglob("*") if p.is_file()] == ["share_vendor.json"]


def test_steam_main_page_language_rows():
    import datetime as dt

    from gmm.sources.steam_survey import parse_main_page
    html = (Path(__file__).parent / "fixtures" / "steam_main_language.html").read_text()
    rows = {r["item"]: r for r in parse_main_page(html)}
    assert set(rows) == {"English", "Russian", "Simplified Chinese", "Polish"}  # resolution rows ignored
    assert rows["Simplified Chinese"]["pct"] == 21.9 and rows["English"]["pct"] == 39.5
    assert rows["English"]["month"] == dt.date(2026, 11, 1) and rows["English"]["section"] == "LANGUAGE"


def test_steam_lock_relocks_when_new_archived_copies_arrive():
    import pandas as pd

    from gmm import verify
    g = {"dataset": "gpu_vendor_share_monthly", "entity": "NVIDIA", "item": "", "period": "2021-10-01",
         "field": "share_pct", "expected": 71.71, "tolerance": 0.005, "locked_on": "2026-12-02",
         "origin": "published by the source; not revised after 2 months"}
    share = pd.DataFrame({"vendor": ["NVIDIA"], "month": ["2021-10-01"], "share_pct": [72.01]})

    def q(fetched):
        return lambda sql: (pd.DataFrame({"f": [fetched]}) if "stg_steam_survey" in sql else share)
    checks, keep = verify.check_locked(q("2026-12-02T10:31:03+00:00"), [g], "2026-12-03")
    assert checks[0]["status"] == "pass" and keep[0]["expected"] == 72.01
    checks, keep = verify.check_locked(q("2026-11-30T00:00:00+00:00"), [g], "2026-12-03")
    assert checks[0]["status"] == "fail" and keep[0]["expected"] == 71.71
