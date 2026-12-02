import datetime as dt

from gmm.sources.release_headlines import parse_headline

D = dt.date(2025, 11, 20)


def test_nvidia_revenue_quarter_and_pct_guidance():
    t = ("NVIDIA today reported revenue for the third quarter ended October 26, 2025, of $57.0 billion, up 22%. "
         "Outlook: Revenue is expected to be $65.0 billion, plus or minus 2%.")
    r = parse_headline(t, D, 1)
    assert r["revenue_usd"] == 57.0e9
    assert r["period_end"] == dt.date(2025, 10, 26)
    assert round(r["guide_low_usd"]) == round(63.7e9) and round(r["guide_high_usd"]) == round(66.3e9)


def test_amd_abs_band_and_calendar_fallback():
    t = ("Record revenue of $9.2 billion. AMD expects revenue to be approximately $9.6 billion, "
         "plus or minus $300 million.")
    r = parse_headline(t, dt.date(2025, 11, 4))
    assert r["revenue_usd"] == 9.2e9
    assert r["period_end"] == dt.date(2025, 9, 30)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (9.3e9, 9.9e9)


def test_meta_range_and_amzn_between():
    r = parse_headline("Revenue was $51.24 billion. We expect total revenue to be in the range of $56-59 billion.", D)
    assert r["revenue_usd"] == 51.24e9 and (r["guide_low_usd"], r["guide_high_usd"]) == (56e9, 59e9)
    r = parse_headline("Net sales increased 13% to $180.2 billion in the third quarter. Net sales are expected to "
                       "be between $206.0 billion and $213.0 billion.", D)
    assert r["revenue_usd"] == 180.2e9 and r["guide_high_usd"] == 213e9


def test_google_and_no_match():
    r = parse_headline("Total revenues in Q3 2025 increased 16%, or 15% in constant currency, to $102.3 billion.", D)
    assert r["revenue_usd"] == 102.3e9
    r = parse_headline("Nothing to see here.", D)
    assert r["revenue_usd"] is None and r["parse_note"] == "no revenue sentence matched"


def test_calendar_fallback_january_rolls_back_year():
    assert parse_headline("x", dt.date(2026, 1, 28))["period_end"] == dt.date(2025, 12, 31)


def test_segment_or_hedging_revenue_sentences_are_not_totals():
    t = ("Other cost of revenues: hedging gains (losses) related to revenue were $150 million. "
         "Consolidated Alphabet revenues increased 25% to $127.6 billion, reflecting strong performance.")
    assert parse_headline(t, D)["revenue_usd"] == 127.6e9


def test_intel_forecast_range_and_micron_plus_minus():
    r = parse_headline("▪Third-quarter revenue was $16.5 billion, up 21%. ▪Forecasting fourth-quarter 2026 revenue "
                       "of $15.0 billion to $16.0 billion; forecasting EPS.", D)
    assert r["revenue_usd"] == 16.5e9 and (r["guide_low_usd"], r["guide_high_usd"]) == (15e9, 16e9)
    r = parse_headline("results for its fourth quarter and full year of fiscal 2026, which ended September 3, 2026. "
                       "•Revenue of $54.23 billion versus $41.46 billion. Outlook FQ1-27 Revenue$61.5 billion ± $1.5 billion",
                       dt.date(2026, 9, 30), 8)
    assert r["revenue_usd"] == 54.23e9 and r["period_end"] == dt.date(2026, 9, 3)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (60e9, 63e9)


def test_amd_pct_band():
    # AMD Q3 2026 release (Nov 3, 2026) moved to a percentage band
    t = ("Record revenue of $13.4 billion. For the fourth quarter of 2026, AMD expects revenue to be approximately "
         "$17 billion, plus or minus 3%, at the mid-point of the revenue range.")
    r = parse_headline(t, dt.date(2026, 11, 3))
    assert round(r["guide_low_usd"]) == round(16.49e9) and round(r["guide_high_usd"]) == round(17.51e9)


def test_stored_releases_reparse_without_the_source_being_due(tmp_path, monkeypatch):
    import pandas as pd

    from gmm.sources import earnings_releases as er
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path))
    store = er.raw_dir("earnings_releases") / "earnings_releases.parquet"
    store.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"ticker": ["AMD"], "accn": ["a"], "filed": [dt.date(2026, 11, 3)], "parser_version": [1],
                  "text": ["AMD expects revenue to be approximately $17 billion, plus or minus 3%."]}).to_parquet(store)
    assert er.reparse_stored() == 1
    df = pd.read_parquet(store)
    assert df["parser_version"].iloc[0] == er.PARSER_VERSION and round(df["guide_high_usd"].iloc[0]) == round(17.51e9)
    assert er.reparse_stored() == 0


# ---- older release formats (2010-2022), phrasing taken from the filed releases ----

def test_nvidia_spelled_out_percent_and_abbreviated_month():
    t = ("NVIDIA today reported revenue for the fourth quarter of fiscal 2014, ended Jan. 26, 2014, of $1.14 billion. "
         "Revenue is expected to be $1.05 billion, plus or minus two percent.")
    r = parse_headline(t, dt.date(2014, 2, 12), 1)
    assert r["period_end"] == dt.date(2014, 1, 26) and r["revenue_usd"] == 1.14e9
    assert round(r["guide_low_usd"]) == round(1.029e9) and round(r["guide_high_usd"]) == round(1.071e9)


def test_nvidia_sequential_guidance_uses_exact_table_revenue():
    t = ("NVIDIA today reported revenue of $1.0 billion for the first quarter of fiscal 2011 ended May 2, 2010. "
         "Quarterly Highlights ($ in millions) Revenue $ 1,001.8 $ 982.5 $ 664.2 "
         "Outlook · Revenue is expected to be down seasonally 3 to 5 percent from the first quarter.")
    r = parse_headline(t, dt.date(2010, 5, 13), 1)
    assert r["revenue_usd"] == 1001.8e6 and r["period_end"] == dt.date(2010, 5, 2)
    assert round(r["guide_low_usd"] / 1e6, 1) == round(1001.8 * 0.95, 1)
    assert round(r["guide_high_usd"] / 1e6, 1) == round(1001.8 * 0.97, 1)
    assert "sequential" in r["parse_note"]


def test_nvidia_flat_plus_or_minus():
    t = ("NVIDIA today reported revenue of $1.07 billion for the third quarter of fiscal 2012 ended Oct. 30, 2011. "
         "Revenue is expected to be relatively flat, plus or minus two percent, from the third quarter.")
    r = parse_headline(t, dt.date(2011, 11, 10), 1)
    assert round(r["guide_low_usd"]) == round(1.07e9 * 0.98) and round(r["guide_high_usd"]) == round(1.07e9 * 1.02)


def test_amd_sequential_both_word_orders():
    a = parse_headline("Revenue was $1.57 billion. AMD expects revenue to increase 10 percent, plus or minus 2 percent, "
                       "sequentially for the third quarter of 2011.", dt.date(2011, 7, 21))
    assert round(a["guide_low_usd"]) == round(1.57e9 * 1.08) and round(a["guide_high_usd"]) == round(1.57e9 * 1.12)
    b = parse_headline("Revenue was $1.307 billion. For Q4 2016, AMD expects revenue to decrease 18 percent "
                       "sequentially, plus or minus 3 percent.", dt.date(2016, 10, 20))
    assert round(b["guide_low_usd"]) == round(1.307e9 * 0.79) and round(b["guide_high_usd"]) == round(1.307e9 * 0.85)


def test_sequential_needs_reported_revenue_and_ignores_year_over_year():
    r = parse_headline("AMD expects revenue to decrease 9 percent, plus or minus 3 percent, sequentially.", D)
    assert r["guide_low_usd"] is None  # no reported revenue to apply it to
    r = parse_headline("Revenue was $5.6 billion. AMD expects revenue to increase 29 percent year-over-year, "
                       "plus or minus 2 percent, sequentially adjusted.", D)
    assert r["guide_low_usd"] is None


def test_intel_colon_and_cfo_commentary_formats():
    r = parse_headline("Q2 2014•Revenue: $13.0 billion, plus or minus $500 million.•Gross margin percentage: 63 "
                       "percent", dt.date(2014, 4, 15))
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (12.5e9, 13.5e9)
    r = parse_headline("Revenue is expected to be $14.3B, plus or minus $500M in the third quarter.", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (13.8e9, 14.8e9)


def test_intel_outlook_tables():
    r = parse_headline("Q3 2016GAAP Non-GAAP RangeRevenue$14.9 billion $14.9 billion ^ +/- $500 millionGross margin", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (14.4e9, 15.4e9)
    r = parse_headline("Q4 2020GAAPNon-GAAPApproximatelyApproximatelyRevenue$17.4 billion$17.4 billion^Operating", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (17.4e9, 17.4e9) and "point guidance" in r["parse_note"]
    r = parse_headline("*Q4 2023GAAP*Non-GAAP*Revenue$14.6-15.6 billion$14.6-15.6 billion^Gross Margin", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (14.6e9, 15.6e9)
    # a full-year table alone is not quarterly guidance
    r = parse_headline("Full-Year 2017GAAP Non-GAAP RangeRevenue$60 billion $60 billion ^ approximately", D)
    assert r["guide_low_usd"] is None


def test_meta_in_a_range_and_micron_hyphen_range():
    r = parse_headline("We expect fourth quarter 2021 total revenue to be in a range of $31.5 billion to $34 billion.", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (31.5e9, 34e9)
    r = parse_headline("FQ3-20GAAP (1) OutlookNon-GAAP (2) OutlookRevenue$4.6 billion - $5.2 billion $4.6 billion", D)
    assert (r["guide_low_usd"], r["guide_high_usd"]) == (4.6e9, 5.2e9)


def test_annual_figure_and_forward_dates_are_skipped():
    t = ("2018 Annual Results•Revenue of $6.48 billion was up 23 percent. Fourth Quarter 2018 Results•Revenue of "
         "$1.42 billion was up 5 percent. AMD's 10-Q for the quarter ended September 27, 2019 will reflect this.")
    r = parse_headline(t, dt.date(2019, 1, 29))
    assert r["revenue_usd"] == 1.42e9 and r["period_end"] == dt.date(2018, 12, 31)
