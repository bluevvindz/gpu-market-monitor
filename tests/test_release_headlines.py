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
