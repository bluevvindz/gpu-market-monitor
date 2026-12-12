import json
from pathlib import Path

from analytics import fixtures, prices, run
from analytics.db import Warehouse


def test_range_position_and_listing_quality():
    import pandas as pd
    assert [prices.range_position(x) for x in (10, 50, 80)] == ["low", "mid", "high"]
    cur = pd.DataFrame({
        "gpu_model": ["ok", "old-gen junk", "stale", "half price", "current flagship", "thin current", "gone"],
        "price_date": ["2026-12-02", "2026-12-02", "2026-11-01", "2026-12-02", "2026-12-02", "2026-12-02", "2024-09-25"],
        "pct_vs_msrp": [40.0, 225.0, 10.0, -70.0, 235.0, 285.0, 5.0],
        "in_production": [True, False, True, True, True, True, False],
        "listings_in_stock": [9, 2, 4, 3, 12, 2, 1], "amazon_listings": [1, 0, 0, 0, 1, 0, 0],
        "range_position": ["mid", "high", "low", "low", "high", "high", "mid"]})
    q = prices.listing_quality(cur).set_index("gpu_model")
    assert "gone" not in q.index                                   # no price for over 90 days: not tracked
    assert q["quality"].to_dict() == {"ok": "ok", "old-gen junk": "superseded", "stale": "stale", "half price": "suspect",
                                      "current flagship": "ok", "thin current": "suspect"}
    # a current card well above MSRP is the squeeze itself: kept, and marked so the page can say why
    assert bool(q.loc["current flagship", "far_above_msrp"]) and q.loc["current flagship", "range_position"] == "high"
    assert "superseded generation" in q.loc["old-gen junk", "quality_reason"]
    assert "only 2 sellers" in q.loc["thin current", "quality_reason"] and "31 days" in q.loc["stale", "quality_reason"]
    assert pd.isna(q.loc["old-gen junk", "range_position"])


def test_superseded_frozen_and_jumped_listings_are_left_out():
    import pandas as pd
    cur = pd.DataFrame({
        "gpu_model": ["old gen at a fair price", "placeholder", "fixed but Amazon sells it", "third-party jump", "Amazon jump", "normal"],
        "price_date": ["2026-12-02"] * 6, "pct_vs_msrp": [8.0, 80.0, 0.0, 280.0, 120.0, 30.0],
        "in_production": [False, True, True, True, True, True],
        "listings_in_stock": [6, 4, 5, 6, 6, 6], "amazon_listings": [1, 0, 1, 0, 1, 0],
        "price_usd": [860.0, 999.0, 549.0, 959.0, 1100.0, 650.0],
        "low_90d": [800.0, 999.0, 549.0, 360.0, 500.0, 600.0], "high_90d": [900.0, 999.0, 549.0, 959.0, 1100.0, 700.0],
        "days_90d": [90, 90, 90, 90, 90, 90]})
    q = prices.listing_quality(cur).set_index("gpu_model")
    assert q["quality"].to_dict() == {"old gen at a fair price": "superseded", "placeholder": "suspect", "fixed but Amazon sells it": "ok",
                                      "third-party jump": "suspect", "Amazon jump": "ok", "normal": "ok"}
    assert "has not moved in 90 days" in q.loc["placeholder", "quality_reason"]
    assert "$360" in q.loc["third-party jump", "quality_reason"]
    assert bool(q.loc["Amazon jump", "far_above_msrp"])


def test_sample_run_writes_site_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("warehouse").mkdir()
    assert run.main(["--sample"]) == 0
    out = Path("data/public/v1/analytics")
    meta = json.loads((out / "meta.json").read_text())
    assert meta["sample"] is True
    cur = json.loads((out / "prices_current.json").read_text())
    assert cur and {"gpu_model", "range_position", "quality", "pct_vs_msrp"} <= cur[0].keys()
    assert all(c["quality"] in {"ok", "suspect", "stale", "superseded"} and (c["range_position"] in {"low", "mid", "high"}) == (c["quality"] == "ok") for c in cur)
    import pandas as pd
    bt = pd.read_csv(out / "downloads" / "forecast_backtest.csv")
    assert {"series", "model", "calendar_quarter", "quarters_ahead", "forecast", "actual", "abs_pct_error"} <= set(bt.columns)
    assert "procedure" in set(bt["model"]) and (out / "downloads" / "revenue_history.csv").exists()


def test_warehouse_reads_marts(tmp_path):
    path = fixtures.build(str(tmp_path / "s.duckdb"))
    wh = Warehouse(path)
    assert wh.has("fct_gpu_share_monthly")
    assert not wh.has("does_not_exist")


def _facts():
    import pandas as pd
    return pd.DataFrame([
        dict(fact_id="an_share_amd", metric="m", entity="AMD", period="2026-11-01", value=14.6, unit="pct", source="s"),
        dict(fact_id="an_share_amd_yoy", metric="m", entity="AMD", period="2026-11-01", value=-0.5, unit="pp", source="s"),
    ])


def test_checker_passes_grounded_draft():
    from analytics import briefing
    d = {"title": "November 2026", "bullets": ["AMD holds {{an_share_amd}}, down {{an_share_amd_yoy}} in Q3."], "body_md": "Quiet month."}
    r = briefing.check(d, _facts())
    assert r.ok and r.numbers_verified == 2
    assert "14.6%" in briefing.render(d, _facts())["bullets"][0]


def test_checker_blocks_typed_number_unknown_fact_and_wrong_direction():
    from analytics import briefing
    f = _facts()
    assert not briefing.check({"title": "t", "bullets": ["AMD holds 15% of GPUs."], "body_md": ""}, f).ok
    assert not briefing.check({"title": "t", "bullets": ["AMD holds {{an_made_up}}."], "body_md": ""}, f).ok
    assert not briefing.check({"title": "t", "bullets": ["AMD is up {{an_share_amd_yoy}}."], "body_md": ""}, f).ok
    # nouns carry direction too: the first real draft wrote "a gain of" beside a negative figure
    assert not briefing.check({"title": "t", "bullets": ["AMD posted a gain of {{an_share_amd_yoy}}."], "body_md": ""}, f).ok


def test_forecast_short_history_falls_back():
    import numpy as np
    import pandas as pd
    from analytics import forecast
    q = pd.date_range("2024-01-01", periods=11, freq="QS")
    seg = pd.DataFrame({"ticker": "AMD", "segment": "gaming", "calendar_quarter": q,
                        "revenue": 1e9 * (1 + 0.02 * np.arange(11))})
    capex = pd.DataFrame({"ticker": "TOTAL", "calendar_quarter": q, "capex": 5e10 * (1 + 0.03 * np.arange(11))})
    out = forecast.run(seg, capex)
    s = out["backtest_summary"].iloc[0]
    assert s["short_history"] and s["best_model"] in forecast.SHORT_MODELS
    # too few out-of-sample tests to calibrate a range: neither a range nor a number is published
    assert out["forecasts"].empty and not s["published"] and "out-of-sample tests" in s["not_published_reason"]
    assert forecast.scenarios(out).empty
    assert forecast.run(seg.head(6), capex) is None


def test_memory_facts_follow_the_page_headline_and_drop_retail_when_absent():
    from analytics import briefing
    h = {"dram_from": "FQ1 2026", "dram_to": "FQ4 2026", "dram_multiple": 3.1, "dram_months": 9,
         "gpu_base_pct": 3.0, "gpu_latest_pct": 58.0, "gpu_latest_month": "2026-11", "nvidia_latest_pct": 61.0, "amd_latest_pct": None,
         "kit_index_latest": 420.0, "kit_index_month": "2026-11", "cpu_index_latest": 93.0, "cpu_index_month": "2026-11"}
    f = briefing.memory_facts(h).set_index("fact_id")
    fmt = lambda i: briefing.format_fact(f.loc[i].to_dict())  # noqa: E731
    assert fmt("an_mem_dram_multiple") == "3.1 times" and fmt("an_mem_dram_from") == "FQ1 2026"
    assert fmt("an_mem_kit_multiple") == "4.2 times" and fmt("an_mem_cpu_change") == "-7.0%"
    assert "an_mem_gpu_nvidia_latest" in f.index and "an_mem_gpu_amd_latest" not in f.index
    # Keepa-derived parts are simply absent when price publishing is off
    sec_only = briefing.memory_facts({k: v for k, v in h.items() if k.startswith("dram")})
    assert set(sec_only["source"]) == {"micron_10q"} and briefing.memory_facts(None).empty


def test_checker_allows_tracked_card_names_but_not_invented_ones(monkeypatch):
    monkeypatch.setattr('analytics.briefing.QUOTE_CARD_PRICES', True)   # the rules for quoting a card, kept for when prices can be quoted
    import pandas as pd
    from analytics import briefing
    f = pd.DataFrame([briefing._fact("an_price_nvidia_geforce_rtx_4080_16gb", "gpu_price", "NVIDIA GeForce RTX 4080 16GB", "2026-12-02", 1499.0, "usd", "keepa"),
                      briefing._fact("an_price_amd_radeon_rx_9070_xt_16gb", "gpu_price", "AMD Radeon RX 9070 XT 16GB", "2026-12-02", 899.0, "usd", "keepa")])
    ok = lambda t: briefing.check({"title": "t", "bullets": [t], "body_md": ""}, f).ok  # noqa: E731
    assert ok("The GeForce RTX 4080 16GB listed at {{an_price_nvidia_geforce_rtx_4080_16gb}}.")
    assert ok("The RTX 4080 and the RX 9070 XT both listed above MSRP.")
    assert not ok("The RTX 4090 listed at {{an_price_nvidia_geforce_rtx_4080_16gb}}.")      # not a tracked card
    assert not ok("The RTX 4080 16GB listed at $1,499.")                                     # a typed price is still caught
    bad = briefing.check({"title": "t", "bullets": ["Prices rose 12% for the RTX 4080."], "body_md": ""}, f)
    assert not bad.ok and "rose 12" in bad.problems[0]


def test_approved_news_is_quoted_verbatim_and_people_cannot_be_named_otherwise():
    from analytics import briefing
    rows = [{"ticker": "NVDA", "date": "2026-11-12", "source": "NVIDIA", "url": "https://example.com/a",
             "statement": "NVIDIA's board announced that Jensen Huang had resigned as chief executive, effective immediately."},
            {"ticker": "ZZZ", "date": "2026-11-12", "statement": "Not a tracked company.", "url": "https://example.com/b"},
            {"ticker": "AMD", "date": "2026-11-13", "statement": "No source given."}]
    f = briefing.news_facts(rows, {"NVDA", "AMD"})
    assert list(f["fact_id"]) == ["an_news_nvda_20261112"]                      # untracked and unsourced rows are dropped
    assert briefing.protected_names(f) == {"Jensen", "Huang"}
    assert briefing.tag_cadence(f, "2026-11")["cadence"].iloc[0] == "event"
    ok = lambda t: briefing.check({"title": "t", "bullets": [t], "body_md": ""}, f)  # noqa: E731
    good = "On November 12, {{an_news_nvda_20261112}}. (company release)"
    assert ok(good).ok
    assert briefing.render({"title": "t", "bullets": [good], "body_md": "x"}, f)["bullets"][0].startswith(
        "On November 12, NVIDIA's board announced that Jensen Huang had resigned as chief executive, effective immediately.")
    bad = ok("Huang's exit rattled investors. {{an_news_nvda_20261112}}.")
    assert not bad.ok and "Huang" in bad.problems[0]


def _price_rows(model, vendor, gen, msrp, months, premium):
    import pandas as pd
    return [dict(price_date=pd.Timestamp(m) + pd.Timedelta(days=d), gpu_model=model, variant="8GB", vendor=vendor, generation=gen,
                 msrp_usd=msrp, min_price_usd=msrp * (1 + premium(pd.Timestamp(m)) / 100)) for m in months for d in (1, 10, 20)]


def test_matched_premium_ignores_basket_changes_and_end_of_life_cards():
    import pandas as pd
    from analytics import prices, squeeze
    months = pd.date_range("2024-01-01", "2025-12-01", freq="MS")
    flat = lambda m: 10.0  # noqa: E731
    rows = []
    for i in range(6):      # six old-generation cards, flat at 10% over MSRP, on sale throughout
        rows += _price_rows(f"Old {i}", "NVIDIA", "Gen 1", 500, months, flat)
    for i in range(6):      # six new cards join in 2025 at 40% over MSRP, also flat
        rows += _price_rows(f"New {i}", "NVIDIA", "Gen 2", 500, months[months >= "2025-01-01"], lambda m: 40.0)
    # one leftover listing of an old card at a silly price after its successor is long out
    rows += _price_rows("Old 0", "NVIDIA", "Gen 1", 500, [], flat)
    p = pd.DataFrame(rows)
    # prices wobble within each month (Keepa records changes), so every card is measured; the monthly median stays put
    p["min_price_usd"] *= 1 + p["price_date"].dt.day.map({2: 0.0, 11: 0.002, 21: -0.002})
    p.loc[(p["gpu_model"] == "Old 0") & (p["price_date"] >= "2025-09-01"), "min_price_usd"] = 5000
    plain = prices.monthly_premium(p)
    plain = plain[plain["vendor"] == "All"].set_index("month")["premium_pct"]
    assert plain.loc["2025-06-01"] > plain.loc["2024-06-01"] + 10          # the plain median jumps when new cards join
    m = prices.matched_premium(p).set_index("month")
    assert abs(m["premium_pct"].max() - m["premium_pct"].min()) < 1e-6      # like for like, nothing moved
    assert m["segment"].nunique() == 1
    assert m["cards"].min() >= prices.MIN_BASKET
    # old-generation cards leave the basket six months after the new generation first appears
    assert m.loc["2025-12-01", "cards"] == 6
    # too few cards: no series, and the test reports an empty sample instead of failing
    thin = prices.matched_premium(p[p["gpu_model"].isin(["Old 1", "Old 2"])])
    assert thin.empty
    seg = pd.DataFrame({"ticker": "NVDA", "segment": ["data center", "gaming"] * 2, "revenue": [1.0, 1.0, 2.0, 1.0],
                        "calendar_quarter": pd.to_datetime(["2025-01-01", "2025-01-01", "2025-04-01", "2025-04-01"])})
    _, st = squeeze.squeeze_index(seg, thin)
    assert st["n"] == 0 and st["n_unit"] == "quarter-over-quarter changes" and not st["conclusive"]


def test_scenarios_need_a_published_base_forecast():
    import pandas as pd
    from analytics import forecast
    drivers = pd.DataFrame([dict(series="AMD data center", beta=1.2, ci95=[0.6, 1.8], p_value=0.001, r2=0.5, n=30)])
    assert forecast.driver_usable(drivers.iloc[0])
    none = forecast.scenarios({"forecasts": pd.DataFrame(columns=["series", "p50", "p10", "p90"]), "capex_drivers": drivers})
    assert none.empty
    fc = pd.DataFrame([dict(series="AMD data center", p50=10e9, p10=9e9, p90=11e9), dict(series="AMD data center", p50=11e9, p10=9.5e9, p90=12.5e9)])
    some = forecast.scenarios({"forecasts": fc, "capex_drivers": drivers})
    assert len(some) == 5 and (some["baseline_p50"] > 0).all() and some["p50"].notna().all()


def test_forecast_log_chain_detects_an_edit():
    import pandas as pd
    from analytics import run
    log = pd.DataFrame([dict(series="NVDA total", model="ets", calendar_quarter="2027-01-01", h=2, origin_quarter="2026-07-01",
                             p50=1.5e11, p10=1.1e11, p90=2.4e11, logged_at="2026-12-02 03:39:23.473091", method_version=2),
                        dict(series="AMD total", model="naive", calendar_quarter="2027-01-01", h=2, origin_quarter="2026-07-01",
                             p50=1.4e10, p10=1.2e10, p90=1.7e10, logged_at="2026-12-02 03:39:23.473091", method_version=2)])
    chained = run.chain_log(log)
    assert chained["prev_hash"].iloc[0] == "" and chained["prev_hash"].iloc[1] == chained["row_hash"].iloc[0]
    assert run.verify_log_chain(chained) and run.verify_log_chain(log)             # a log from before hashing passes
    edited = chained.copy()
    edited.loc[0, "p50"] = 1.6e11                                                    # rewrite an old forecast
    assert not run.verify_log_chain(edited)
    assert not run.verify_log_chain(chained.iloc[1:])                               # or delete one
    # appending keeps earlier hashes unchanged
    more = run.chain_log(pd.concat([chained, log.iloc[[0]].assign(series="INTC total")], ignore_index=True))
    assert list(more["row_hash"][:2]) == list(chained["row_hash"])


def test_matched_premium_treats_unrecorded_months_as_missing_not_flat():
    import pandas as pd
    from analytics import prices, squeeze
    months = pd.date_range("2023-01-01", "2026-06-01", freq="MS")
    rows = []
    for i in range(6):
        rows += _price_rows(f"Card {i}", "NVIDIA", "Gen 1", 500, months, lambda m: 10.0 + (m.month % 3))
    p = pd.DataFrame(rows)
    p["min_price_usd"] *= 1 + p["price_date"].dt.day.map({2: 0.0, 11: 0.002, 21: -0.002})
    # Keepa recorded nothing for most cards from Feb to Nov 2024: the daily table carries one price forward
    stale = (p["price_date"] >= "2024-02-01") & (p["price_date"] < "2024-12-01") & (p["gpu_model"] != "Card 0")
    first = p[stale].sort_values("price_date").groupby("gpu_model")["min_price_usd"].transform("first")
    p.loc[stale, "min_price_usd"] = first
    m = prices.matched_premium(p).set_index("month")
    assert not any(pd.Timestamp("2024-04-01") <= t <= pd.Timestamp("2024-10-01") for t in m.index)   # missing, not flat
    assert m["segment"].nunique() == 2
    dc = pd.DataFrame({"calendar_quarter": pd.date_range("2023-01-01", "2026-04-01", freq="QS"), "dc_share_pct": range(14)})
    _, st = squeeze.squeeze_index(pd.DataFrame(), m.reset_index(), dc)
    q = squeeze.quarterly_changes(squeeze.squeeze_index(pd.DataFrame(), m.reset_index(), dc)[0])
    assert not any(k.startswith("2024") and k[-1] in "234" for k in q.index)   # no change spans the gap
    assert st["segments"] == 2


def test_squeeze_verdict_needs_to_survive_dropping_one_quarter():
    import numpy as np
    import pandas as pd
    from analytics import squeeze
    dx = [0.5, -0.4, 0.3, -0.2, 0.6, -0.5, 0.1, -0.3, 0.4, -0.1, 0.2, -0.6, 5.0]   # one launch quarter: both jump
    dy = [0.3, 0.8, -0.6, -0.2, -0.4, 0.5, 0.7, -0.8, -0.3, 0.6, -0.5, 0.2, 40.0]
    dc_lv, pr_lv = np.cumsum([80.0] + dx), np.cumsum([5.0] + dy)
    q = pd.date_range("2022-01-01", periods=len(dc_lv), freq="QS")
    dc = pd.DataFrame({"calendar_quarter": q, "dc_share_pct": dc_lv})
    df = pd.DataFrame({"month": [t + pd.DateOffset(months=k) for t in q for k in range(3)],
                       "premium_pct": np.repeat(pr_lv, 3), "vendor": "All", "segment": 1})
    _, st = squeeze.squeeze_index(pd.DataFrame(), df, dc)
    assert st["n"] == 13 and st["p_value"] < 0.05
    assert st["most_influential_quarter"] == "2025Q2" and st["p_value_without_it"] >= 0.05
    assert st["robust"] is False and not st["conclusive"]


def test_model_forecasts_are_not_published(tmp_path, monkeypatch):
    """The site withdrew its own forecasts: no forward number is published, logged or passed to the briefing,
    while the backtest evidence and guidance comparison are still written."""
    import json
    import subprocess
    import sys
    env = {**__import__("os").environ, "GMM_DATA_DIR": str(tmp_path)}
    env.pop("GMM_PUBLISH_MODEL_FORECASTS", None)
    subprocess.run([sys.executable, "-m", "analytics.run", "--sample"], check=True, env=env, capture_output=True)
    found = {p.name: p for p in tmp_path.rglob("*.json")}
    fc = json.loads(found["forecasts.json"].read_text())
    assert fc["discontinued"]["date"] == "2026-12-02"
    assert not [r for r in fc["series"] if r["kind"] == "forecast"] and not fc["company_totals"]
    assert [r for r in fc["series"] if r["kind"] == "actual"]
    ladder = json.loads(found["forecast_ladder.json"].read_text())
    assert ladder["ladder"] and ladder["summary"]
    cx = json.loads(found["capex_scenarios.json"].read_text())
    assert not cx["scenarios"] and "next_two_quarters" not in cx["baseline"]
    assert not [f for f in json.loads(found["facts.json"].read_text()) if str(f["fact_id"]).startswith("an_fc_")]
    logs = list(tmp_path.rglob("forecast_log.csv"))
    assert not logs or all(len(p.read_text().strip().splitlines()) <= 1 for p in logs)
    assert list(tmp_path.rglob("forecast_backtest.csv"))


def _fake_fits(monkeypatch, full, drops):
    """Patch squeeze._fit: `full` = (slope, p_hac, p_ols) for the whole sample; `drops` maps a dropped
    quarter's position to the same triple for that refit (others repeat the full fit)."""
    import types
    from analytics import squeeze

    def fit(qd, cov):
        n_full = fit.n
        key = None if len(qd) == n_full else next(i for i in range(n_full) if fit.idx[i] not in set(qd.index))
        slope, ph, po = drops.get(key, full)
        return types.SimpleNamespace(params={"dc_share_pct": slope}, pvalues={"dc_share_pct": ph if cov == "HAC" else po},
                                     conf_int=lambda: __import__("pandas").DataFrame({0: [0.0, 0.0], 1: [0.0, 0.0]}, index=["const", "dc_share_pct"]))
    monkeypatch.setattr(squeeze, "_fit", fit)
    return fit


def _squeeze_inputs(n=13):
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(0)
    q = pd.date_range("2022-01-01", periods=n + 1, freq="QS")
    dc = pd.DataFrame({"calendar_quarter": q, "dc_share_pct": 80 + np.cumsum(rng.normal(0, 1, n + 1))})
    df = pd.DataFrame({"month": [t + pd.DateOffset(months=k) for t in q for k in range(3)],
                       "premium_pct": np.repeat(5 + np.cumsum(rng.normal(0, 1, n + 1)), 3), "vendor": "All", "segment": 1})
    return dc, df


def test_squeeze_sign_flip_away_from_the_largest_p_value_is_not_robust(monkeypatch):
    import pandas as pd
    from analytics import squeeze
    dc, df = _squeeze_inputs()
    qd = squeeze.quarterly_changes(squeeze.squeeze_index(pd.DataFrame(), df, dc)[0])
    fit = _fake_fits(monkeypatch, (2.0, 0.01, 0.01), {0: (2.0, 0.04, 0.02), 5: (-0.5, 0.02, 0.03)})
    fit.n, fit.idx = len(qd), list(qd.index)
    _, st = squeeze.squeeze_index(pd.DataFrame(), df, dc)
    # quarter 0 has the largest p and keeps the sign; quarter 5 flips the sign: not robust
    assert st["most_influential_quarter"] == str(qd.index[0])
    assert str(qd.index[5]) in st["loo_flips"] and st["robust"] is False and not st["conclusive"]


def test_squeeze_p_just_under_005_is_significant_unrounded(monkeypatch):
    import pandas as pd
    from analytics import squeeze
    dc, df = _squeeze_inputs()
    qd = squeeze.quarterly_changes(squeeze.squeeze_index(pd.DataFrame(), df, dc)[0])
    fit = _fake_fits(monkeypatch, (2.0, 0.0496, 0.0499), {})
    fit.n, fit.idx = len(qd), list(qd.index)
    _, st = squeeze.squeeze_index(pd.DataFrame(), df, dc)
    assert st["conclusive"] is True and st["robust"] is True
    # an OLS refit that loses significance counts as a flip too
    fit2 = _fake_fits(monkeypatch, (2.0, 0.0496, 0.0499), {3: (2.0, 0.0496, 0.0501)})
    fit2.n, fit2.idx = len(qd), list(qd.index)
    _, st = squeeze.squeeze_index(pd.DataFrame(), df, dc)
    assert st["robust"] is False and not st["conclusive"]
