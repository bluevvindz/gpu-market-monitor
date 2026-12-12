"""Bottleneck page analytics: margin episodes, Micron price vs volume, NVIDIA customer periods."""
import pandas as pd
import pytest

from analytics import bottleneck as b


def co_rows(pairs):
    q = pd.date_range("2024-01-01", periods=len(pairs), freq="QS")
    rows = []
    for d, (nv, mu) in zip(q, pairs):
        # NVIDIA's quarter ends late in the 1st month after the calendar quarter; Micron's about a month later
        nv_end, mu_end = d + pd.DateOffset(months=3, days=25), d + pd.DateOffset(months=4, days=27)
        rows += [dict(ticker="NVDA", calendar_quarter=d, period_end=nv_end, fiscal_label="x", operating_margin=nv, gross_margin=0.7, revenue=1.0),
                 dict(ticker="MU", calendar_quarter=d + pd.DateOffset(months=3), period_end=mu_end, fiscal_label="y", operating_margin=mu, gross_margin=0.5, revenue=1.0)]
    return pd.DataFrame(rows)


def test_margin_episodes_find_runs_and_ongoing():
    m = b.margins(co_rows([(0.6, 0.7), (0.6, 0.65), (0.6, 0.5), (0.6, 0.61), (0.6, 0.8)]))
    s = b.margin_episodes(m)
    assert [(e["start_label"], e["quarters"], e["ongoing"]) for e in s["episodes"]] == [("Q1 2024", 2, False), ("Q4 2024", 2, True)]
    assert s["mu_ahead_now"] and s["latest"] == {"NVDA": 60.0, "MU": 80.0}
    assert s["episodes"][-1]["peak_gap_pp"] == 20.0


def test_margins_computed_when_mart_lacks_the_ratio():
    co = co_rows([(0.5, 0.2)]).drop(columns=["operating_margin", "gross_margin"]).assign(operating_income=0.3, gross_profit=0.6)
    assert b.margins(co)["operating_margin"].tolist() == [30.0, 30.0]


def test_pairs_each_nvidia_quarter_with_nearest_micron_quarter():
    m = b.margins(co_rows([(0.6, 0.7), (0.6, 0.65)]))
    mu = m[m.ticker == "MU"].set_index("calendar_quarter")
    nv = m[m.ticker == "NVDA"].set_index("calendar_quarter")
    gap = (mu["period_end"] - nv["period_end"]).dt.days
    assert gap.between(25, 40).all()  # about a month, not the two a calendar-bucket match would give


def test_micron_bit_wording():
    s = ("Sales of DRAM products increased 60% primarily due to a mid-40% range increase in bit shipments and a "
         "low-teen percentage range increase in average selling prices.")
    assert b.bits_stated(s) == ("mid-40% range", 44.0, 46.0)
    s = "Sales of DRAM products decreased 51% primarily due to a high-40% range decline in average selling prices and decreases in bit shipments in the high-single-digit percent range."
    assert b.bits_stated(s) == ("high-single-digit percent range", -9.0, -7.0)


def test_price_volume_split_uses_micron_range_and_adds_up():
    asp = pd.DataFrame([dict(fiscal_year=2026, fiscal_quarter=0, basis="fy", dram_sales_change_pct=252.0, asp_low=179.0, asp_high=181.0),
                        dict(fiscal_year=2024, fiscal_quarter=0, basis="fy", dram_sales_change_pct=60.0, asp_low=13.0, asp_high=14.0),
                        dict(fiscal_year=2026, fiscal_quarter=2, basis="qoq", dram_sales_change_pct=74.0, asp_low=64.0, asp_high=66.0)])
    d = b.dram_price_volume(asp).set_index("fiscal_year")
    assert list(d.index) == [2024, 2026]
    r = d.loc[2026]
    assert r.volume_mid_pct == pytest.approx((3.52 / 2.80 - 1) * 100, abs=0.1)
    assert r.volume_low_pct < r.volume_mid_pct < r.volume_high_pct  # higher price -> lower implied volume
    assert r.price_log_pts + r.volume_log_pts == pytest.approx(100 * 1.2585, abs=0.2)  # ln(3.52)
    assert d.loc[2024].price_share < 0.5 < r.price_share


def test_customer_periods_and_fiscal_labels():
    cc = pd.DataFrame([
        dict(period_start="2025-07-28", period_end="2025-10-26", period_kind="quarter", member=m, share_pct=v, form="10-Q", filed="2025-11-19", url="u")
        for m, v in [("CustomerAMember", 22.0), ("CustomerBMember", 15.0), ("CustomerCMember", 13.0), ("CustomerDMember", 11.0)]
    ] + [dict(period_start="2022-05-02", period_end="2022-07-31", period_kind="quarter", member="", share_pct=None, form="10-Q", filed="2022-08-31", url="u"),
         dict(period_start="2025-01-27", period_end="2026-01-25", period_kind="year", member="CustomerOneMember", share_pct=22.0, form="10-K", filed="2026-02-25", url="u")])
    out = b.customer_concentration(cc).set_index("fiscal_label")
    assert out.loc["Q3 FY2026", "combined_pct"] == 61.0 and out.loc["Q3 FY2026", "customers_10pct"] == 4
    assert out.loc["Q2 FY2023", "customers_10pct"] == 0 and pd.isna(out.loc["Q2 FY2023", "largest_pct"])
    assert out.loc["FY2026", "kind"] == "year"


@pytest.mark.parametrize("end,kind,label", [("2025-10-26", "quarter", "Q3 FY2026"), ("2022-05-01", "quarter", "Q1 FY2023"),
                                            ("2026-01-25", "year", "FY2026"), ("2021-01-31", "year", "FY2021")])
def test_nvda_fiscal_label(end, kind, label):
    assert b.nvda_fiscal_label(end, kind) == label


def test_missing_quarter_breaks_a_run_and_is_reported():
    import pandas as pd
    from analytics.bottleneck import margin_episodes
    q = ["2010-01-01", "2010-07-01", "2010-10-01"]  # 2010-04-01 has no pair
    m = pd.DataFrame([{"calendar_quarter": pd.Timestamp(d), "ticker": t, "fiscal_label": "x", "operating_margin": v, "gross_margin": None}
                      for d, mu, nv in zip(q, [20, 17, 8], [14, 12, 20]) for t, v in (("MU", mu), ("NVDA", nv))])
    s = margin_episodes(m)
    assert [e["quarters"] for e in s["episodes"]] == [1, 1]
    assert s["missing_quarters"] == ["Q2 2010"] and s["quarters_compared"] == 3


def test_stated_clause_copies_micron_wording():
    from analytics.bottleneck import stated_clause
    s = ("Sales of DRAM products increased 252% primarily due to an approximate 180% increase in average selling prices "
         "and a mid-20% range increase in bit shipments.")
    assert stated_clause(s, "average selling price") == "an approximate 180% increase in average selling prices"
    assert stated_clause(s, "bit shipment") == "a mid-20% range increase in bit shipments"
    assert stated_clause(None, "bit shipment") is None


def test_latest_pair_reports_each_company_quarter_end():
    s = b.margin_episodes(b.margins(co_rows([(0.6, 0.7), (0.66, 0.81)])))
    ends = s["latest_period_end"]
    assert set(ends) == {"NVDA", "MU"} and ends["NVDA"] < ends["MU"]
