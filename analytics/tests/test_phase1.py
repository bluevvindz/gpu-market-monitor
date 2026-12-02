import json
from pathlib import Path

from analytics import fixtures, prices, run
from analytics.db import Warehouse


def test_classify_thresholds():
    assert prices.classify(0, 10) == "buy"
    assert prices.classify(6, 10) == "fair"
    assert prices.classify(25, 50) == "wait"
    assert prices.classify(0, 80) == "wait"


def test_sample_run_writes_site_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("warehouse").mkdir()
    assert run.main(["--sample"]) == 0
    out = Path("data/public/v1/analytics")
    meta = json.loads((out / "meta.json").read_text())
    assert meta["sample"] is True
    cur = json.loads((out / "prices_current.json").read_text())
    assert cur and {"gpu_model", "signal", "pct_vs_msrp"} <= cur[0].keys()
    assert all(c["signal"] in {"buy", "fair", "wait"} for c in cur)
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


def test_checker_allows_tracked_card_names_but_not_invented_ones():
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
