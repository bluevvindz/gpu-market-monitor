"""Checks against primary sources (gmm/verify.py).

Each test reproduces an error class found in the 2026-12-02 accuracy audit
and asserts that the verifier would have caught it.
"""
import json
from pathlib import Path

import duckdb
import pandas as pd

from gmm import verify

FIX = Path(__file__).parent / "fixtures"


def warehouse(tables: dict[str, pd.DataFrame]):
    c = duckdb.connect()
    c.sql("create schema marts")
    for name, df in tables.items():
        c.register("tmp_df", df)
        c.sql(f"create table marts.{name} as select * from tmp_df")
        c.unregister("tmp_df")
    return lambda sql: c.sql(sql).df()


def golden(*rows):
    cols = ["dataset", "entity", "item", "period", "field", "expected", "tolerance", "source_url"]
    return [dict(zip(cols, r, strict=True)) for r in rows]


def seg_df(rows):
    return pd.DataFrame(rows, columns=["ticker", "segment", "segment_group", "calendar_quarter", "period_end",
                                       "revenue", "revenue_yoy"])


def test_golden_catches_stitched_segment_history():
    # Intel Q4 2023 Client was published as $11.9B; Intel reported $8.8B.
    q = warehouse({"fct_segment_revenue_quarterly": seg_df([
        ("INTC", "Client Computing", "client", "2023-10-01", "2023-12-30", 11.891e9, None)])})
    g = golden(("segment_revenue_quarterly", "INTC", "Client Computing", "2023-10-01", "revenue", "8844000000",
                "500000", "https://www.sec.gov/x"))
    res = verify.check_golden(q, g)
    assert res[0]["status"] == "fail" and res[0]["section"] == "revenue"


def test_golden_missing_value_fails():
    q = warehouse({"fct_segment_revenue_quarterly": seg_df([
        ("INTC", "Client Computing", "client", "2024-10-01", "2024-12-28", 8.769e9, None)])})
    g = golden(("segment_revenue_quarterly", "INTC", "Client Computing", "2024-10-01", "revenue_yoy", "-0.09",
                "0.006", "https://www.sec.gov/x"))
    assert verify.check_golden(q, g)[0]["status"] == "fail"


def test_real_golden_file_is_well_formed():
    rows = verify.load_golden(verify.GOLDEN)
    assert len(rows) >= 50
    for r in rows:
        assert r["dataset"] in verify.TABLE, r
        assert r["source_url"].startswith("https://"), r
        float(r["expected"]), float(r["tolerance"])
        pd.Timestamp(r["period"])


def test_basis_check_catches_mixed_basis_change():
    # The homepage showed share of ALL GPUs (71.6%) with a change computed on
    # share of IDENTIFIED GPUs (78%).
    months = pd.to_datetime(["2025-11-01", "2026-11-01"])
    df = pd.DataFrame({"month": months, "vendor": "NVIDIA", "share_pct": [72.56, 71.55],
                       "share_of_identified_pct": [79.448, 78.154],
                       "yoy_change_pp": [None, -1.294], "identified_yoy_change_pp": [None, -1.294]})
    res = {c["id"]: c["status"] for c in verify.check_basis(warehouse({"fct_gpu_share_monthly": df}))}
    assert res["basis:yoy_change_pp"] == "fail"
    assert res["basis:identified_yoy_change_pp"] == "pass"


def test_reconcile_flags_segments_not_adding_up():
    seg = seg_df([("AMD", "Data Center", "data_center", "2026-07-01", "2026-09-26", 8.546e9, None),
                  ("AMD", "Client and Gaming", "client_gaming", "2026-07-01", "2026-09-26", 3.722e9, None),
                  ("AMD", "Embedded", "other", "2026-07-01", "2026-09-26", 2.0e9, None)])
    co = pd.DataFrame({"ticker": ["AMD"], "calendar_quarter": ["2026-07-01"], "revenue": [13.377e9]})
    res = verify.check_reconcile(warehouse({"fct_segment_revenue_quarterly": seg, "fct_company_quarterly": co}))
    assert [r["status"] for r in res] == ["fail"]


def test_extreme_growth_needs_confirmation():
    seg = seg_df([("INTC", "Client Computing", "client", "2026-07-01", "2026-09-26", 8.1e9, 0.0),
                  ("INTC", "Data Center and AI", "data_center", "2026-07-01", "2026-09-26", 9e9, 4.5)])
    q = warehouse({"fct_segment_revenue_quarterly": seg})
    assert [r["status"] for r in verify.check_plausible(q, golden=[])] == ["fail"]
    assert verify.check_plausible(q, golden=[], confirmed={("INTC", "Data Center and AI", "2026-07")})[0]["status"] == "pass"


def test_release_parsers_read_real_release_wording():
    get = lambda f: verify._text((FIX / "releases" / f).read_text())  # noqa: E731
    assert verify.parse_release("NVDA", get("nvda_q3fy27.html")) == {
        "revenue": (115.8e9, 0.051e9), "segment:Data Center": (107.6e9, 0.051e9)}
    amd = verify.parse_release("AMD", get("amd_q3_2026.html"))
    assert amd["revenue"][0] == 13_377e6 and amd["segment:Data Center"][0] == 8.5e9
    intc = verify.parse_release("INTC", get("intc_q3_2026.html"))
    assert intc["revenue"][0] == 16.5e9 and intc["segment:Data Center and AI"][0] == 7.3e9


class FakeHttp:
    """EDGAR double: one earnings 8-K per company, releases from fixtures."""
    FILINGS = {1045810: ("2026-11-17", "0001045810-26-000088", "nvda_q3fy27.html"),
               2488: ("2026-11-03", "0000002488-26-000188", "amd_q3_2026.html"),
               50863: ("2026-10-29", "0000050863-26-000188", "intc_q3_2026.html")}

    class R:
        def __init__(self, body):
            self.text = body if isinstance(body, str) else json.dumps(body)

        def json(self):
            return json.loads(self.text)

    def get(self, url):
        for cik, (filed, accn, fx) in self.FILINGS.items():
            if f"CIK{cik:010d}" in url:
                return self.R({"filings": {"recent": {"form": ["8-K"], "filingDate": [filed], "reportDate": [filed],
                                                      "accessionNumber": [accn], "items": ["2.02,9.01"],
                                                      "primaryDocument": ["x.htm"]}}})
            if accn.replace("-", "") in url:
                if url.endswith("index.json"):
                    return self.R({"directory": {"item": [{"name": "x.htm"}, {"name": fx.replace(".html", "ex99.htm")}]}})
                return self.R((FIX / "releases" / fx).read_text())
        raise AssertionError(url)


def test_release_cross_check_pending_match_and_mismatch():
    co = pd.DataFrame({"ticker": ["NVDA", "AMD", "INTC"],
                       "period_end": pd.to_datetime(["2026-07-26", "2026-09-26", "2026-09-26"]),
                       "calendar_quarter": pd.to_datetime(["2026-04-01", "2026-07-01", "2026-07-01"]),
                       "revenue": [96.221e9, 13.377e9, 15.0e9]})   # Intel deliberately wrong
    seg = seg_df([("AMD", "Data Center", "data_center", "2026-07-01", "2026-09-26", 8.546e9, 0.97)])
    q = warehouse({"fct_company_quarterly": co, "fct_segment_revenue_quarterly": seg})
    checks, pending, confirmed = verify.check_edgar(q, FakeHttp(), today=pd.Timestamp("2026-12-02").date())
    status = {c["id"]: c["status"] for c in checks}
    # NVIDIA announced Aug-Oct but the 10-Q isn't in the data: pending, not a failure
    assert [p["ticker"] for p in pending] == ["NVDA"] and pending[0]["release_figures"]["revenue"] == 115.8e9
    assert status["release:AMD:revenue:2026-07"] == "pass"
    assert status["release:AMD:segment:Data Center:2026-07"] == "pass"
    assert ("AMD", "Data Center", "2026-07") in confirmed
    assert status["release:INTC:revenue:2026-07"] == "fail"


def test_held_section_keeps_its_original_since_date():
    fail = {"id": "x", "section": "revenue", "status": "fail", "detail": "bad"}
    prev = {"sections": {"revenue": {"status": "held", "since": "2026-12-01T00:00:00"}}}
    out = verify.summarize([fail], [], prev, "2026-12-02T00:00:00")
    assert out["sections"]["revenue"] == {"status": "held", "since": "2026-12-01T00:00:00",
                                          "reason": "1 check(s) failed, e.g. bad", "failed": ["x"]}
    assert out["sections"]["share"]["status"] == "ok"
