"""Memory squeeze analytics: the DRAM index chain, labels, and the card and kit summaries."""

import pandas as pd
import pytest

from analytics import memory


def asp_rows():
    # Micron's own statements (10-Q FQ1-FQ3 FY26, FQ1 FY26 year-over-year, FQ2-FQ3 FY25)
    r = [(2026, 1, 2025, 4, "qoq", 19, 21), (2026, 2, 2026, 1, "qoq", 64, 66), (2026, 3, 2026, 2, "qoq", 60, 63),
         (2026, 1, 2025, 1, "yoy", 34, 36), (2025, 2, 2025, 1, "qoq", 4, 6), (2025, 3, 2025, 2, "qoq", -3, -1)]
    df = pd.DataFrame(r, columns=["fiscal_year", "fiscal_quarter", "compare_fy", "compare_fq", "basis", "asp_low", "asp_high"])
    df["asp_mid"] = (df.asp_low + df.asp_high) / 2
    df["asp_phrase"], df["url"] = "x", "https://www.sec.gov/x"
    return df


def test_labels_follow_micron_fiscal_calendar():
    assert memory.fq_label(2026, 1) == "Sep–Nov 2025"
    assert memory.fq_label(2026, 2) == "Dec 2025–Feb 2026"
    assert memory.fq_label(2026, 4) == "Jun–Aug 2026"
    assert memory.fq_mid_month(2026, 1) == pd.Timestamp("2025-10-01")


def test_index_chains_qoq_and_fills_q4_from_yoy():
    d = memory.dram_price_index(asp_rows()).set_index(["fiscal_year", "fiscal_quarter"])
    assert d.loc[(2025, 4), "index"] == 100
    assert d.loc[(2026, 1), "index"] == pytest.approx(120, abs=0.1)
    assert d.loc[(2026, 3), "index"] == pytest.approx(100 * 1.2 * 1.65 * 1.615, abs=0.2)
    # FQ4 FY25 is never stated quarter-on-quarter: FQ3 FY25 comes from 1.35 / 1.20 / 1.05 / 0.98 via the year-over-year line
    assert d.loc[(2025, 3), "index"] == pytest.approx(100 * 1.2 / 1.35 * 1.05 * 0.98, abs=0.2)
    assert d.loc[(2026, 3), "index_low"] < d.loc[(2026, 3), "index"] < d.loc[(2026, 3), "index_high"]
    assert not d.loc[(2026, 2), "derived"]


def test_disconnected_quarters_are_not_invented():
    rows = asp_rows()
    rows = pd.concat([rows, pd.DataFrame([dict(fiscal_year=2019, fiscal_quarter=2, compare_fy=2019, compare_fq=1, basis="qoq",
                                               asp_low=5, asp_high=5, asp_mid=5, asp_phrase="x", url="u")])])
    d = memory.dram_price_index(rows, since_fy=2018)
    assert 2019 not in set(d["fiscal_year"])


def prices():
    rows = []
    for card, variant, vendor, msrp, base, late in [
        ("NVIDIA GeForce RTX 5060 Ti", "16GB", "NVIDIA", 429, 440, 800), ("NVIDIA GeForce RTX 5060 Ti", "8GB", "NVIDIA", 379, 370, 480),
        ("AMD Radeon RX 9060 XT", "16GB", "AMD", 349, 380, 600), ("AMD Radeon RX 9060 XT", "8GB", "AMD", 299, 270, 450),
        ("NVIDIA GeForce RTX 5090", "32GB", "NVIDIA", 1999, 2700, 6700)]:
        gen = "RTX 50 (Blackwell)" if vendor == "NVIDIA" else "RX 9000 (RDNA 4)"
        for day in pd.date_range("2025-09-01", "2026-11-30"):
            p = base if day < pd.Timestamp("2026-02-01") else late
            rows.append(dict(price_date=day, gpu_model=card, variant=variant, vendor=vendor, generation=gen, msrp_usd=msrp, min_price_usd=p))
    return pd.DataFrame(rows)


def test_card_premiums_exclude_the_5090_and_pair_up_same_chips():
    series, ai, cards = memory.gpu_premium(prices())
    assert set(ai["gpu_model"]) == {"NVIDIA GeForce RTX 5090"}
    assert "RTX 5090 32GB" not in set(cards["card"])
    fit = memory.card_fit(cards)
    pairs = {p["gpu_model"]: p["extra_rise_usd"] for p in fit["same_chip_pairs"]}
    assert pairs["NVIDIA GeForce RTX 5060 Ti"] == pytest.approx((800 - 440) - (480 - 370))
    h = memory.headline(pd.DataFrame(), series)
    assert h["gpu_latest_pct"] is not None
    assert h["nvidia_cards"] + h["amd_cards"] == h["cards"]
    # launch context: every card in today's basket has a launch premium and an age, and the trough sits in the full-basket months
    assert h["launch_cards"] == h["cards"] and h["card_age_min"] <= h["card_age_months"] <= h["card_age_max"]
    if h.get("basket_full_from"):
        assert h["trough_month"] >= h["basket_full_from"]


def test_control_index_is_relative_and_never_prices():
    days = pd.date_range("2025-09-01", "2025-11-30")
    rows = [dict(price_date=d, product="DDR5 kit", product_type="DDR5", min_price_usd=100 if d.month < 11 else 250) for d in days]
    rows += [dict(price_date=d, product="Ryzen", product_type="CPU", min_price_usd=400 if d.month < 11 else 380) for d in days]
    out = memory.control_index(pd.DataFrame(rows))
    assert set(out.columns) >= {"month", "memory_index", "cpu_index"} and not any("price" in c for c in out.columns)
    nov = out[out["month"] == "2025-11-01"].iloc[0]
    assert nov["memory_index"] == 250 and nov["cpu_index"] == 95
    assert not out["partial"].any()  # data runs to Nov 30


def test_short_card_months_are_left_out_before_the_median():
    p = prices()
    # a card priced only 3 days in March 2026 at a wild premium must not move March
    extra = pd.DataFrame([dict(price_date=pd.Timestamp("2026-03-0%d" % d), gpu_model="AMD Radeon RX 9070", variant="16GB",
                               vendor="AMD", generation="RX 9000 (RDNA 4)", msrp_usd=549, min_price_usd=2000) for d in (1, 2, 3)])
    base, _, _ = memory.gpu_premium(p)
    withx, _, _ = memory.gpu_premium(pd.concat([p, extra], ignore_index=True))
    m = pd.Timestamp("2026-03-01")
    assert withx.loc[withx["month"] == m, "all_pct"].iloc[0] == base.loc[base["month"] == m, "all_pct"].iloc[0]
    assert withx.loc[withx["month"] == m, "cards"].iloc[0] == base.loc[base["month"] == m, "cards"].iloc[0]


def test_swapping_one_card_breaks_the_basket_even_at_the_same_count():
    p = prices()
    # Before Jan 2026 the 8GB 9060 XT is replaced by another card: four cards every month either way.
    swap = p[(p["variant"] == "8GB") & (p["vendor"] == "AMD") & (p["price_date"] < "2026-01-01")].assign(gpu_model="AMD Radeon RX 7600", variant="8GB")
    keep = p[~((p["variant"] == "8GB") & (p["vendor"] == "AMD") & (p["price_date"] < "2026-01-01"))]
    series, _, _ = memory.gpu_premium(pd.concat([keep, swap.assign(generation="RX 9000 (RDNA 4)")], ignore_index=True))
    assert series.loc[~series["partial"], "cards"].nunique() == 1
    h = memory.headline(pd.DataFrame(), series)
    assert h["basket_full_from"] == "2026-01" and not h["cards_constant"]
    assert h["basket_changed_to"] == "2025-12"


def test_one_thin_month_does_not_reset_the_basket():
    p = prices()
    # the 16GB 5060 Ti is out of stock for most of March 2026 (5 priced days)
    thin = (p["gpu_model"] == "NVIDIA GeForce RTX 5060 Ti") & (p["variant"] == "16GB") & (p["price_date"].between("2026-03-06", "2026-03-31"))
    series, _, _ = memory.gpu_premium(p[~thin])
    h = memory.headline(pd.DataFrame(), series)
    base, _, _ = memory.gpu_premium(p)
    assert h["basket_full_from"] == memory.headline(pd.DataFrame(), base)["basket_full_from"]
    assert series.loc[series["month"] == pd.Timestamp("2026-03-01"), "cards"].iloc[0] == 3
