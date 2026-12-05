import base64
import json

import pandas as pd
import pytest

from analytics import briefing, llm_auth

FED = {"ANTHROPIC_FEDERATION_RULE_ID": "fdrl_test", "ANTHROPIC_ORGANIZATION_ID": "00000000-0000-0000-0000-000000000000"}
ALL = [*FED, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE",
       "ANTHROPIC_PROFILE", "ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ALL:
        monkeypatch.delenv(k, raising=False)


def jwt(sub):
    seg = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{seg({'alg': 'none'})}.{seg({'sub': sub})}.sig"


def test_modes_in_order(monkeypatch):
    assert llm_auth.available() == []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert llm_auth.available() == ["api_key"]
    for k, v in FED.items():
        monkeypatch.setenv(k, v)
    assert llm_auth.available() == ["api_key"]  # ids alone are not enough: no identity token source
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    assert llm_auth.available() == ["keyless", "api_key"]


def test_empty_ci_variables_do_not_enable_keyless(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_FEDERATION_RULE_ID", "")
    monkeypatch.setenv("ANTHROPIC_ORGANIZATION_ID", "")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    assert llm_auth.available() == []


def test_keyless_client_ignores_stored_key(monkeypatch):
    for k, v in FED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    monkeypatch.setattr(llm_auth, "_github_identity_token", lambda: jwt("repo:o/r:ref:refs/heads/main"))
    c = llm_auth.client("keyless")
    assert c.api_key is None  # federation, not the key
    import os
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test"  # restored for the fallback
    assert llm_auth.client("api_key").api_key == "sk-test"


def test_subject():
    assert llm_auth.token_subject(jwt("repo:o/r:ref:refs/heads/main")) == "repo:o/r:ref:refs/heads/main"
    assert llm_auth.token_subject("garbage") == "?"


def test_falls_back_to_key_when_keyless_fails(monkeypatch):
    class Msg:
        stop_reason = "end_turn"
        usage = type("U", (), {"input_tokens": 1000, "output_tokens": 500})()
        content = [type("B", (), {"type": "text", "text": '{"title": "t", "bullets": [], "body_md": ""}'})()]

    class Client:
        def __init__(self, mode):
            self.mode, self.messages = mode, self

        def create(self, **kw):
            if self.mode == "keyless":
                raise RuntimeError("Authentication failed")
            return Msg()

    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless", "api_key"])
    monkeypatch.setattr(llm_auth, "client", Client)
    facts = pd.DataFrame([{"fact_id": "a", "value": 1}])
    draft = briefing.draft_with_claude(facts, [], "2026-11")
    assert draft["_auth"] == "api_key" and draft["_usage"]["output_tokens"] == 500
    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless"])
    with pytest.raises(RuntimeError):
        briefing.draft_with_claude(facts, [], "2026-11")


def test_dates_are_not_numbers_but_figures_are():
    facts = pd.DataFrame([{"fact_id": "a", "value": 1.0}])
    ok = {"title": "t", "bullets": ["Return to November 30 was {{a}} in Q3 2026."], "body_md": ""}
    assert briefing.check(ok, facts).ok
    bad = {"title": "t", "bullets": ["Share rose to 71 percent, see {{a}}."], "body_md": ""}
    assert not briefing.check(bad, facts).ok


def test_model_gets_latest_period_only():
    facts = pd.DataFrame([
        {"fact_id": "s.2026-10", "metric": "share", "entity": "AMD", "period": "2026-10", "value": 1.0, "unit": "pct"},
        {"fact_id": "s.2026-11", "metric": "share", "entity": "AMD", "period": "2026-11", "value": 2.0, "unit": "pct"},
        {"fact_id": "an_share_amd", "metric": "share", "entity": "AMD", "period": "2026-11", "value": 3.0, "unit": "pct"},
        {"fact_id": "an_fc_x", "metric": "fc", "entity": "NVDA", "period": "2026-Q4", "value": 4.0, "unit": "usd"},
    ])
    assert [f["fact_id"] for f in briefing.facts_for_model(facts)] == ["s.2026-11", "an_fc_x"]


def test_probe_reports_first_working_mode(monkeypatch):
    class Client:
        def __init__(self, mode):
            self.mode, self.messages = mode, self

        def count_tokens(self, **kw):
            if self.mode == "keyless":
                raise RuntimeError("Authentication failed")

    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless", "api_key"])
    monkeypatch.setattr(llm_auth, "client", Client)
    assert llm_auth.probe("m") == {"ok": True, "mode": "api_key", "tried": ["keyless", "api_key"]}
    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless"])
    assert llm_auth.probe("m") == {"ok": False, "mode": None, "tried": ["keyless"]}


def test_empty_optional_variables_are_hidden_from_the_sdk(monkeypatch):
    import os

    import anthropic

    seen = {}

    def fake(**kw):
        seen.update({k: os.environ.get(k) for k in ("ANTHROPIC_SERVICE_ACCOUNT_ID", "ANTHROPIC_WORKSPACE_ID", "ANTHROPIC_API_KEY")})

    for k, v in FED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ANTHROPIC_IDENTITY_TOKEN", jwt("repo:o/r:ref:refs/heads/main"))
    monkeypatch.setenv("ANTHROPIC_SERVICE_ACCOUNT_ID", "")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(anthropic, "Anthropic", fake)
    llm_auth.client("keyless")
    assert seen == {"ANTHROPIC_SERVICE_ACCOUNT_ID": None, "ANTHROPIC_WORKSPACE_ID": "wrkspc_x", "ANTHROPIC_API_KEY": None}


def test_format_fact_units():
    f = lambda v, u: briefing.format_fact({"value": v, "unit": u})
    assert f(0.2607, "ratio") == "26.1%"
    assert f(-0.0302, "ratio") == "-3.0%"
    assert f("FY2026 Q3", "label") == "FY2026 Q3"
    assert f(732.92, "usd") == "$732.92"
    assert f(64601000000.0, "usd") == "$64.6 billion"


def test_nvda_dc_share_uses_company_revenue():
    from analytics.run import nvda_dc_share
    seg = pd.DataFrame([
        {"ticker": "NVDA", "calendar_quarter": "2026-04-01", "segment": "data_center", "revenue": 80.0},
        {"ticker": "NVDA", "calendar_quarter": "2026-04-01", "segment": "edge", "revenue": 30.0},
        {"ticker": "AMD", "calendar_quarter": "2026-04-01", "segment": "data_center", "revenue": 5.0},
    ])
    co = pd.DataFrame([{"ticker": "NVDA", "calendar_quarter": "2026-04-01", "revenue": 100.0}])
    out = nvda_dc_share(seg, co)
    assert out["dc_share_pct"].tolist() == [80.0]


def test_segment_sum_check_flags_only_overshoot():
    from analytics.run import segment_sum_check
    seg = pd.DataFrame([
        {"ticker": "INTC", "calendar_quarter": "2026-07-01", "segment": "client", "revenue": 90.0},
        {"ticker": "INTC", "calendar_quarter": "2026-07-01", "segment": "data_center", "revenue": 40.0},
        {"ticker": "AMD", "calendar_quarter": "2026-07-01", "segment": "data_center", "revenue": 40.0},
    ])
    co = pd.DataFrame([{"ticker": "INTC", "calendar_quarter": "2026-07-01", "revenue": 100.0},
                       {"ticker": "AMD", "calendar_quarter": "2026-07-01", "revenue": 100.0}])
    assert segment_sum_check(seg, co) == [{"ticker": "INTC", "quarter": "2026-07-01", "segments_over_total_pct": 30.0}]


def test_held_sections_maps_verification_file(tmp_path):
    from analytics import run
    assert run.held_sections(tmp_path / "missing.json") == {}
    f = tmp_path / "verification.json"
    f.write_text('{"sections": {"revenue": {"status": "held", "reason": "Intel segments mislabelled", '
                 '"since": "2026-12-02"}, "share": {"status": "ok"}}}')
    assert run.held_sections(f) == {"revenue": "held: Intel segments mislabelled since 2026-12-02"}
    f.write_text("not json")
    assert run.held_sections(f) == {}


def test_glitch_months_prefers_pipeline_flag():
    import pandas as pd
    from analytics import run
    share = pd.DataFrame({"month": pd.to_datetime(["2026-03-01", "2026-04-01"]), "is_survey_anomaly": [True, False]})
    assert run.glitch_months(share) == {"2026-03"}
    assert run.glitch_months(share.drop(columns="is_survey_anomaly")) == run.STEAM_GLITCH_MONTHS


def test_render_drops_sign_after_direction_word_and_flags_causal_claims():
    import pandas as pd
    from analytics import briefing
    facts = pd.DataFrame([
        dict(fact_id="a", metric="m", entity="e", period="p", value=-25.5, unit="pct", source="s"),
        dict(fact_id="b", metric="m", entity="e", period="p", value=-3.0, unit="pct", source="s"),
        dict(fact_id="c", metric="m", entity="e", period="p", value=-0.05, unit="ratio", source="s")])
    draft = {"title": "t", "bullets": ["NVDA dropped {{a}} against a {{b}} decline. Margin was {{c}}."], "body_md": "x"}
    assert briefing.render(draft, facts)["bullets"][0] == "NVDA dropped 25.5% against a 3.0% decline. Margin was -5.0%."
    bad = {"title": "t", "bullets": ["That demand shows up at the chipmakers."], "body_md": "x"}
    assert any("causal" in p for p in briefing.check(bad, facts).problems)


def test_results_overdue_uses_filing_lag_and_release_dates():
    import pandas as pd
    from analytics import run
    ends = pd.to_datetime(["2026-01-25", "2026-04-26", "2026-07-26"])
    co = pd.DataFrame({"ticker": "NVDA", "period_end": ends, "last_filed": ends + pd.Timedelta(days=30),
                       "revenue": [1.0, 2.0, 3.0]})
    assert run.results_overdue(co, today="2026-11-10") == {}
    assert "NVDA" in run.results_overdue(co, today="2026-12-02")
    rel = pd.DataFrame({"ticker": ["NVDA", "NVDA"], "filed": ["2026-08-26", "2026-11-17"]})
    hit = run.results_overdue(co, rel, today="2026-11-18")
    assert hit["NVDA"]["newer_release_filed"] == "2026-11-17"


def test_segment_growth_stays_on_one_basis_and_never_divides_by_a_null():
    import pandas as pd
    from analytics import run
    seg = pd.DataFrame({
        "ticker": ["INTC", "INTC", "AMD", "AMD"],
        "calendar_quarter": ["2025-07-01", "2024-07-01", "2022-10-01", "2021-10-01"],
        "segment": ["Data Center and AI", "Data Center and AI", "Embedded", "Embedded"],
        "segment_group": ["data_center", "data_center", "other", "other"],
        # 2025 DCAI includes NEX (recast); the mart's yoy is on the recast basis
        "revenue": [4.1e9, 3.3e9, 1.397e9, None],
        "revenue_yoy": [0.05, -0.09, None, None],
    })
    out = run.normalize_segments(seg).set_index(["ticker", "calendar_quarter"])
    assert abs(out.loc[("INTC", pd.Timestamp("2025-07-01")), "revenue_yoy"] - 0.05) < 1e-9   # not 4.1/3.3-1 = +24%
    assert pd.isna(out.loc[("AMD", pd.Timestamp("2022-10-01")), "revenue_yoy"])               # not Infinity
    assert ("AMD", pd.Timestamp("2021-10-01")) not in out.index                                 # null stays null, not $0


def test_export_never_writes_non_finite_numbers(tmp_path, monkeypatch):
    import json
    import pandas as pd
    from analytics import export
    monkeypatch.setattr(export, "OUT", tmp_path)
    p = export.write("x", pd.DataFrame({"a": [1.0, float("inf"), float("-inf"), float("nan")]}))
    assert json.loads(p.read_text(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c))) is not None
    assert "Infinity" not in p.read_text() and "NaN" not in p.read_text()


def _co_and_releases():
    import pandas as pd
    q = pd.to_datetime(["2025-07-01", "2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01"])
    ends = pd.to_datetime(["2025-07-27", "2025-10-26", "2026-01-25", "2026-04-26", "2026-07-26"])
    co = pd.DataFrame({"ticker": "NVDA", "calendar_quarter": q, "period_end": ends,
                       "revenue": [50e9, 60e9, 70e9, 80e9, 90e9], "revenue_yoy": 0.5,
                       "last_filed": ends + pd.Timedelta(days=30)})
    rel = pd.DataFrame({"ticker": "NVDA", "filed": list(ends[2:] + pd.Timedelta(days=24)) + [pd.Timestamp("2026-11-17")],
                        "period_end": list(ends[2:]) + [pd.Timestamp("2026-10-25")],
                        "calendar_quarter": list(q[2:]) + [pd.Timestamp("2026-10-01")],
                        "revenue_usd": [70e9, 80.1e9, 90e9, 115.8e9], "xbrl_revenue": [70e9, 80e9, 90e9, None],
                        "guide_low_usd": None, "guide_high_usd": None, "url": "https://example.test/r"})
    return co, rel


def test_press_release_quarter_is_trusted_only_after_matching_filings():
    from analytics import run
    co, rel = _co_and_releases()
    press = run.trusted_press_quarters(co, rel)
    assert len(press) == 1 and press["revenue"].iloc[0] == 115.8e9
    assert abs(press["revenue_yoy"].iloc[0] - (115.8 / 60 - 1)) < 1e-9
    facts = run.release_facts(press)
    assert "an_release_nvda_revenue" in set(facts["fact_id"])
    # with the release quarter added, NVDA is no longer waiting on results
    import pandas as pd
    ext = pd.concat([co, press[co.columns]], ignore_index=True)
    assert run.results_overdue(co, rel, today="2026-12-02") and not run.results_overdue(ext, rel, today="2026-12-02")
    bad = rel.copy()
    bad.loc[1, "revenue_usd"] = 85e9  # parser disagreed with the filing by more than 1%
    assert run.trusted_press_quarters(co, bad).empty
    wild = rel.copy()
    wild.loc[3, "revenue_usd"] = 300e9  # implausible jump: likely a parsing error
    assert run.trusted_press_quarters(co, wild).empty


def test_draft_mode_saves_for_review_and_does_not_publish(tmp_path, monkeypatch):
    from analytics import briefing, export, fixtures, run
    from analytics.db import Warehouse
    monkeypatch.setattr(export, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(export, "OUT", tmp_path / "public" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "state")
    monkeypatch.setattr(briefing, "MODE", "draft")
    monkeypatch.setattr(run.llm_auth, "available", lambda: False)
    monkeypatch.setattr(run, "retract_outdated_briefings", lambda: [])
    wh = Warehouse(fixtures.build())
    share, seg = wh.read("fct_gpu_share_monthly"), wh.read("fct_segment_revenue_quarterly")
    st = run.run_briefing(share, seg, None, None, None, sample=False)
    assert st["status"] == "draft ready for review" and st["mode"] == "draft"
    assert list((tmp_path / "state" / "briefing_drafts").glob("*.json"))
    assert not list((tmp_path / "public" / "analytics" / "briefings").glob("*.json")) if (tmp_path / "public" / "analytics" / "briefings").exists() else True
    # unchanged figures: the saved draft is reused, not rewritten
    monkeypatch.setattr(briefing, "draft_template", lambda *a: (_ for _ in ()).throw(AssertionError("redrafted")))
    assert run.run_briefing(share, seg, None, None, None, sample=False)["status"] == "draft ready for review"


def test_auto_mode_is_blocked_by_a_skeptic_blocker(tmp_path, monkeypatch):
    from analytics import briefing, export, fixtures, run
    from analytics.db import Warehouse
    monkeypatch.setattr(export, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(export, "OUT", tmp_path / "public" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "state")
    monkeypatch.setattr(briefing, "MODE", "auto")
    monkeypatch.setattr(run.llm_auth, "available", lambda: True)
    monkeypatch.setattr(run, "retract_outdated_briefings", lambda: [])
    monkeypatch.setattr(briefing, "draft_with_claude", lambda f, a, m, **k: {**briefing.draft_template(f, a, m), "_auth": "test", "_usage": {}})
    verdict = {"verdict": "revise", "summary": "s", "_usage": {},
               "issues": [{"quote": "q", "problem": "overclaims", "severity": "blocker"}]}
    monkeypatch.setattr(briefing, "critique_with_claude", lambda d, f, m: dict(verdict))
    wh = Warehouse(fixtures.build())
    share, seg = wh.read("fct_gpu_share_monthly"), wh.read("fct_segment_revenue_quarterly")
    st = run.run_briefing(share, seg, None, None, None, sample=False)
    assert st["status"] == "held for review" and any("overclaims" in p for p in st["problems"])
    assert not (tmp_path / "public" / "analytics" / "briefings").exists()


def test_facts_are_tagged_with_cadence_and_freshness():
    import pandas as pd
    from analytics import briefing
    f = pd.DataFrame([
        dict(fact_id="steam_1", metric="gpu_share", entity="NVIDIA", period="2026-11", value=71.5, unit="pct", source="steam"),
        dict(fact_id="px_1", metric="close_price", entity="NVDA", period="2026-11-30", value=1.0, unit="usd", source="prices"),
        dict(fact_id="sec_1", metric="revenue", entity="NVDA", period="2026-Q3", value=1.0, unit="usd", source="sec"),
        dict(fact_id="sec_2", metric="revenue", entity="AMD", period="2026-Q3", value=1.0, unit="usd", source="sec"),
        dict(fact_id="an_fc_nvda_total", metric="revenue_forecast_p50", entity="NVDA total", period="2027-01-01", value=1.0, unit="usd", source="analytics"),
    ])
    t = briefing.tag_cadence(f, "2026-11", {"NVDA"}).set_index("fact_id")
    assert list(t["cadence"]) == ["monthly", "daily", "quarterly", "quarterly", "quarterly"]
    assert t.loc["sec_1", "new_this_month"] == True and t.loc["sec_2", "new_this_month"] == False  # noqa: E712
    assert t.loc["steam_1", "new_this_month"] is None and t.loc["an_fc_nvda_total", "new_this_month"] == False  # noqa: E712
    assert "cadence" in briefing.facts_for_model(t.reset_index())[0]


def test_guidance_is_scored_against_the_next_quarter():
    import pandas as pd
    from analytics import forecast
    co = pd.DataFrame({"ticker": "NVDA", "calendar_quarter": ["2026-04-01", "2026-07-01"], "revenue": [100e9, 110e9]})
    rel = pd.DataFrame({"ticker": "NVDA", "filed": ["2026-05-20", "2026-08-26"], "calendar_quarter": ["2026-01-01", "2026-04-01"],
                        "guide_low_usd": [98e9, 99e9], "guide_high_usd": [102e9, 101e9]})
    g = forecast.guidance_scores(co, rel)
    assert list(g["calendar_quarter"].dt.strftime("%Y-%m-%d")) == ["2026-04-01", "2026-07-01"]
    assert g["ape_pct"].round(2).tolist() == [0.0, round(10 / 110 * 100, 2)]
    assert g["inside_range"].tolist() == [True, False]


def test_procedure_error_and_band_calibration():
    import numpy as np, pandas as pd
    from analytics import forecast
    rng = np.random.default_rng(0)
    n = 40
    def bt(scale):
        return pd.DataFrame({"origin": np.repeat(np.arange(12, 12 + n), 1), "h": 1,
                             "log_err": rng.normal(0, scale, n), "actual": 100.0}).assign(fc=lambda d: 100 / np.exp(d["log_err"]))
    good, bad = bt(0.02), bt(0.2)
    proc = forecast.procedure_backtest({"naive": bad, "ets": good})
    assert (proc["model"].iloc[5:] == "ets").all()  # once errors are known, the better model is picked
    # a band whose errors grow over time is too narrow out of sample, and gets widened
    grow = bt(0.02).assign(log_err=lambda d: d["log_err"] * np.linspace(1, 8, n))
    cal = forecast.calibrate_band(grow)
    assert cal["coverage_80_pct"] < 80 and cal["band_widen_factor"] > 1


def test_guidance_replaces_our_forecast_where_it_has_been_closer():
    import pandas as pd
    from analytics import run
    q = pd.date_range("2025-01-01", periods=6, freq="QS")
    fc = pd.DataFrame({"series": "NVDA total", "ticker": "NVDA", "segment": "total", "model": "naive",
                       "calendar_quarter": [q[-1] + pd.offsets.QuarterBegin(1, startingMonth=1), q[-1] + pd.offsets.QuarterBegin(2, startingMonth=1)],
                       "p50": 100.0, "p10": 90.0, "p90": 110.0, "h": [1, 2]})
    summary = pd.DataFrame([{"series": "NVDA total", "published": True, "not_published_reason": None, "beats_naive": False,
                             "h2_mape_pct": 10.0, "h2_repeat_yoy_mape_pct": 12.0}])
    errors = pd.DataFrame({"calendar_quarter": q, "actual": 100.0, "fc": 85.0})
    out = {"forecasts": fc, "backtest_summary": summary, "horizon_errors": {"NVDA total": {1: {"errors": errors}}}}
    g = pd.DataFrame({"ticker": "NVDA", "calendar_quarter": list(q) + [fc["calendar_quarter"].iloc[0]],
                      "guide_low": 97.0, "guide_mid": 99.0, "guide_high": 101.0,
                      "actual": [100.0] * 6 + [None], "ape_pct": [1.0] * 6 + [None], "inside_range": [True] * 6 + [None]})
    ours, summ, shown = run.apply_guidance(out, g, required=True)
    assert ours.empty and summ["guidance_beats_us"].iloc[0]
    assert shown["kind"].tolist() == ["guidance"] and shown["p50"].iloc[0] == 99.0
    # no guidance yet, and it is required: the total waits
    ours, summ, shown = run.apply_guidance(out, None, required=True)
    assert ours.empty and "guidance" in summ["not_published_reason"].iloc[0]
    # not required (sample data): ours stands
    assert len(run.apply_guidance(out, None, required=False)[0]) == 2


def test_price_facts_keep_variants_apart_and_leave_out_suspect_listings():
    import pandas as pd
    from analytics import briefing
    share = pd.DataFrame({"month": pd.to_datetime(["2026-11-01"]), "vendor": ["NVIDIA"], "share_pct": [70.0],
                          "mom_change_pp": [0.1], "yoy_change_pp": [-1.0]})
    row = dict(vendor="NVIDIA", msrp_usd=429.0, price_usd=450.0, price_date="2026-12-01", pct_vs_msrp=4.9,
               low_90d=400.0, high_90d=470.0, percentile_365d=50.0, change_30d_pct=1.0)
    pc = pd.DataFrame([{**row, "gpu_model": "RTX 5060 Ti", "variant": "8GB"},
                       {**row, "gpu_model": "RTX 5060 Ti", "variant": "16GB", "price_usd": 520.0},
                       {**row, "gpu_model": "RTX 5090", "variant": "", "price_usd": 6550.0, "pct_vs_msrp": 227.7},
                       {**row, "gpu_model": "RTX 4090", "variant": "", "price_usd": 4890.0, "pct_vs_msrp": 205.8, "in_production": False},
                       {**row, "gpu_model": "Arc B580", "variant": "", "price_date": "2026-11-04"}])
    pc["in_production"] = pc["in_production"].fillna(True).astype(bool)
    seg = pd.DataFrame({"ticker": ["NVDA"], "segment": ["data_center"], "calendar_quarter": ["2026-07-01"], "revenue": [1e9], "revenue_yoy": [0.5]})
    f = briefing.build_facts(share, pc, None, None, seg)
    ids = list(f["fact_id"])
    assert len(ids) == len(set(ids))
    assert "an_price_rtx_5060_ti_8gb" in ids and "an_price_rtx_5060_ti_16gb" in ids
    assert "an_price_rtx_5090" in ids                      # a current card far above MSRP is a real price
    assert not any("4090" in i or "b580" in i for i in ids)   # a superseded card's leftover listing and a stale price are not
    assert f.set_index("fact_id").loc["an_price_unquoted_count", "value"] == 2


def test_a_drop_takes_no_minus_sign():
    import pandas as pd
    from analytics import briefing
    f = pd.DataFrame([dict(fact_id="x", metric="m", entity="e", period="2026-11", value=-9.7, unit="pct", source="s")])
    out = briefing.render({"title": "t", "bullets": ["The largest monthly drop was {{x}}."], "body_md": "b"}, f)
    assert out["bullets"][0] == "The largest monthly drop was 9.7%."


def test_event_tsmc_and_relative_return_facts():
    import pandas as pd
    from analytics import briefing
    ev = pd.DataFrame({"ticker": ["NVDA", "NVDA", "NVDA", "MSFT"], "filed": ["2026-11-12", "2026-11-17", "2026-10-02", "2026-11-12"],
                       "item_code": ["5.02", "2.02", "5.02", "5.02"],
                       "item_label": ["Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain Officers"] * 4})
    e = briefing.event_facts(ev, "2026-11", {"NVDA", "AMD", "INTC"})
    assert list(e["fact_id"]) == ["an_event_nvda_20261112_502", "an_event_item_502"]
    assert e["value"].iloc[0] == "a Form 8-K on November 12, 2026 under Item 5.02"
    assert e["value"].iloc[1].startswith("Item 5.02 covers: departure of Directors")   # the SEC's wording, once
    t = briefing.tsmc_facts(pd.DataFrame({"month": ["2026-09-01", "2026-10-01"], "revenue_ntd_m": [511860.0, 586890.0],
                                          "yoy_pct": [54.6, 59.7], "mom_pct": [-0.6, 14.7]}))
    assert briefing.format_fact(t.iloc[0].to_dict()) == "NT$586.9 billion" and t["period"].iloc[0] == "2026-10"
    f = pd.DataFrame([dict(fact_id=f"return_1m.{k}", metric="total_return_1m", entity=k.upper(), period="2026-11-30", value=v, unit="ratio", source="prices")
                      for k, v in {"nvda": -0.2545, "soxx": -0.1225, "spy": -0.03}.items()])
    r = briefing.relative_return_facts(f)
    assert list(r["fact_id"]) == ["an_rel_nvda_vs_soxx_1m"] and round(r["value"].iloc[0], 1) == -13.2
    tagged = briefing.tag_cadence(pd.concat([e, t, r], ignore_index=True), "2026-11", set()).set_index("fact_id")
    assert tagged.loc["an_event_nvda_20261112_502", "cadence"] == "event" and tagged.loc["an_tsmc_revenue", "cadence"] == "monthly"


def test_watch_facts_are_dated_and_tagged_upcoming():
    from analytics import briefing
    w = briefing.watch_facts("2026-11", {"NVDA": "2027-02-24", "AMD": "2026-12-20", "INTC": "2027-06-01"})
    v = dict(zip(w["fact_id"], w["value"]))
    assert v["an_watch_tsmc"] == "TSMC's November revenue report, due around December 10"
    assert v["an_watch_steam"].startswith("Valve's December hardware survey")
    assert "an_watch_results_amd" in v and "an_watch_results_intc" not in v
    t = briefing.tag_cadence(w, "2026-11", set())
    assert set(t["cadence"]) == {"upcoming"}


def test_briefing_spend_is_recorded_per_pass_and_summed(tmp_path, monkeypatch):
    from analytics import briefing, export, fixtures, run
    from analytics.db import Warehouse
    monkeypatch.setattr(export, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(export, "OUT", tmp_path / "public" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "state")
    monkeypatch.setattr(briefing, "MODE", "draft")
    monkeypatch.setattr(run.llm_auth, "available", lambda: True)
    monkeypatch.setattr(run, "retract_outdated_briefings", lambda: [])
    d_use = {"input_tokens": 40000, "output_tokens": 900, "cost_usd": 0.25}
    s_use = {"input_tokens": 30000, "output_tokens": 500, "cost_usd": 0.18}
    monkeypatch.setattr(briefing, "draft_with_claude",
                        lambda f, a, m, **k: {**briefing.draft_template(f, a, m), "_auth": "test", "_usage": dict(d_use)})
    monkeypatch.setattr(briefing, "critique_with_claude",
                        lambda d, f, m: {"verdict": "pass", "summary": "s", "issues": [], "_usage": dict(s_use)})
    wh = Warehouse(fixtures.build())
    share, seg = wh.read("fct_gpu_share_monthly"), wh.read("fct_segment_revenue_quarterly")
    st = run.run_briefing(share, seg, None, None, None, sample=False)
    assert st["usage_by_pass"] == {"draft": d_use, "skeptic": s_use}
    assert st["usage"] == {"input_tokens": 70000, "output_tokens": 1400, "cost_usd": 0.43}
    assert st["spend_to_date"]["runs_with_model_calls"] == 1 and st["spend_to_date"]["cost_usd"] == 0.43
    # the next run reuses the saved draft: no new spend, but the draft's cost is still reported
    again = run.run_briefing(share, seg, None, None, None, sample=False)
    assert "usage" not in again and again["saved_draft_usage"]["by_pass"]["skeptic"] == s_use
    assert again["spend_to_date"]["cost_usd"] == 0.43


def test_monthly_spend_ceiling_stops_model_calls_and_keeps_the_saved_draft(tmp_path, monkeypatch):
    from analytics import briefing, export, fixtures, run
    from analytics.db import Warehouse
    monkeypatch.setattr(export, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(export, "OUT", tmp_path / "public" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "state")
    monkeypatch.setattr(briefing, "MODE", "draft")
    monkeypatch.setattr(briefing, "MONTHLY_BUDGET_USD", 1.0)
    monkeypatch.setattr(run.llm_auth, "available", lambda: True)
    monkeypatch.setattr(run, "retract_outdated_briefings", lambda: [])
    calls = []
    def fake_draft(f, a, m, **k):
        calls.append(1)
        return {**briefing.draft_template(f, a, m), "_auth": "test", "_usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.6}}
    monkeypatch.setattr(briefing, "draft_with_claude", fake_draft)
    monkeypatch.setattr(briefing, "critique_with_claude",
                        lambda d, f, m: {"verdict": "pass", "summary": "s", "issues": [], "_usage": {"cost_usd": 0.5}})
    wh = Warehouse(fixtures.build())
    share, seg = wh.read("fct_gpu_share_monthly"), wh.read("fct_segment_revenue_quarterly")
    first = run.run_briefing(share, seg, None, None, None, sample=False)
    assert first["spend_this_month_usd"] == 1.1 and "budget" not in first and len(calls) == 1
    # a prompt change would normally force a redraft; past the ceiling it must not call the model
    monkeypatch.setattr(briefing, "DRAFTER_VERSION", briefing.DRAFTER_VERSION + 1)
    second = run.run_briefing(share, seg, None, None, None, sample=False)
    assert len(calls) == 1 and second["budget"]["exceeded"] and second["status"] == "draft ready for review"
    assert second["spend_this_month_usd"] == 1.1
    # last month's spend does not count against this month
    assert run.briefing_spend_this_month(now=__import__("pandas").Timestamp.now(tz="UTC") + __import__("pandas").DateOffset(months=1)) == 0


def _framing_facts():
    rows = [dict(fact_id="an_mem_dram_multiple", metric="dram_price_multiple", value=3.2, unit="multiple"),
            dict(fact_id="an_mem_gpu_latest", metric="gpu_price_vs_msrp_month_avg", value=69.0, unit="pct"),
            dict(fact_id="an_mem_gpu_cards", metric="gpu_price_vs_msrp_cards", value=16.0, unit="count"),
            dict(fact_id="an_squeeze_corr", metric="squeeze_correlation", value=-0.4, unit="corr"),
            dict(fact_id="an_event_nvda_20261112_502", metric="sec_8k_filing", value="a Form 8-K on November 12, 2026 under Item 5.02", unit="label"),
            dict(fact_id="return_1m.nvda.2026-11-30", metric="total_return_1m", value=-0.255, unit="ratio"),
            dict(fact_id="an_rel_nvda_vs_soxx_1m", metric="return_1m_minus_chip_index", value=-13.2, unit="pp"),
            dict(fact_id="an_price_card_a_vs_msrp", metric="gpu_price_vs_msrp", value=97.9, unit="pct"),
            dict(fact_id="an_price_card_b_vs_msrp", metric="gpu_price_vs_msrp", value=56.0, unit="pct"),
            dict(fact_id="price_index_yoy.cuur0000seee01.2026-09", metric="price_index_yoy_pct", value=9.7, unit="pct"),
            dict(fact_id="price_index_yoy.cuur0000seee.2026-09", metric="price_index_yoy_pct", value=-1.1, unit="pct"),
            dict(fact_id="price_index_yoy.pcu334413334413.2026-10", metric="price_index_yoy_pct", value=-2.7, unit="pct")]
    return pd.DataFrame([{**r, "entity": "x", "period": "2026-11", "source": "t"} for r in rows])


def test_framing_checks_catch_what_the_skeptic_flagged(monkeypatch):
    monkeypatch.setattr('analytics.briefing.QUOTE_CARD_PRICES', True)   # the rules for quoting a card, kept for when prices can be quoted
    from analytics import briefing
    f = _framing_facts()
    bad = {"title": "t", "bullets": ["Cards averaged {{an_mem_gpu_latest}} over MSRP; DRAM reached {{an_mem_dram_multiple}} over the same broad window."],
           "body_md": "**Markets.** NVIDIA fell {{return_1m.nvda.2026-11-30}}. NVIDIA filed {{an_event_nvda_20261112_502}}.\n\n"
                      "**Gamers.** Computers were up {{price_index_yoy.cuur0000seee01.2026-09}}.\n\n"
                      "**Street prices.** Card A sold {{an_price_card_a_vs_msrp}} above MSRP."}
    p = " | ".join(briefing.framing_problems(bad, f))
    for needle in ("do not call it an average", "same broad window", "shares a paragraph", "an_mem_gpu_cards", "an_squeeze_corr",
                   "information technology commodities", "semiconductor producer price index"):
        assert needle in p, needle
    good = {"title": "t", "bullets": ["Across {{an_mem_gpu_cards}} cards, the median was {{an_mem_gpu_latest}} over MSRP."],
            "body_md": "**Squeeze.** Micron's average DRAM price reached {{an_mem_dram_multiple}}. The median card was {{an_mem_gpu_latest}} over MSRP. The earlier test gives {{an_squeeze_corr}}.\n\n"
                       "**Gamers.** Computers were up {{price_index_yoy.cuur0000seee01.2026-09}}, IT commodities down "
                       "{{price_index_yoy.cuur0000seee.2026-09}} and semiconductor producer prices down {{price_index_yoy.pcu334413334413.2026-10}}.\n\n"
                       "**Filings and events.** NVIDIA filed {{an_event_nvda_20261112_502}}.\n\n"
                       "**Markets.** NVIDIA fell {{return_1m.nvda.2026-11-30}}, {{an_rel_nvda_vs_soxx_1m}} more than the chip index.\n\n"
                       "**Street prices.** Card B sold {{an_price_card_b_vs_msrp}} above MSRP."}
    assert briefing.framing_problems(good, f) == []
    assert briefing.format_fact(f[f.fact_id == "an_squeeze_corr"].iloc[0].to_dict()) == "-0.40"


def test_watch_facts_use_company_names():
    from analytics import briefing
    w = briefing.watch_facts("2026-11", {"INTC": "2027-01-22"})
    assert w.loc[w.fact_id == "an_watch_results_intc", "value"].iloc[0].startswith("Intel's next quarterly results")


def test_events_need_a_bullet_and_prices_no_judgement_words(monkeypatch):
    monkeypatch.setattr('analytics.briefing.QUOTE_CARD_PRICES', True)   # the rules for quoting a card, kept for when prices can be quoted
    from analytics import briefing
    f = pd.concat([_framing_facts(), pd.DataFrame([dict(fact_id="an_news_nvda_20261112", metric="company_event", value="the board announced a change",
                                                         unit="label", entity="NVDA", period="2026-11-12", source="NVIDIA")])], ignore_index=True)
    d = {"title": "t", "bullets": ["Steam was little changed."],
         "body_md": "**Filings and events.** On November 12, {{an_news_nvda_20261112}}. This was disclosed in an 8-K the same day.\n\n"
                    "**Street prices.** Card B sat just {{an_price_card_b_vs_msrp}} over MSRP."}
    p = " | ".join(briefing.framing_problems(d, f))
    assert "no bullet carries one" in p and "judgement word" in p
    d["bullets"] = ["On November 12, {{an_news_nvda_20261112}}."]
    d["body_md"] = d["body_md"].replace("sat just", "was")
    assert briefing.framing_problems(d, f) == []
    assert not [x for x in briefing.check(d, f).problems if "number typed" in x]   # "8-K" is a form name, not a figure
    assert "<br>" in briefing.render({"title": "t", "bullets": ["b"], "body_md": "**Watch.** one\ntwo"}, f)["body_html"]


def test_yearly_share_change_across_the_relabel_is_like_for_like_only():
    facts = pd.DataFrame([
        dict(fact_id="gpu_share.amd.2026-11", metric="gpu_share_of_all_steam_gpus_pct", entity="AMD", period="2026-11", value=14.2, unit="pct"),
        dict(fact_id="gpu_share.amd.2026-11.yoy_pp", metric="gpu_share_of_all_steam_gpus_yoy_change_pp", entity="AMD", period="2026-11", value=0.8, unit="pp"),
        dict(fact_id="an_cards_amd", metric="steam_share_of_graphics_cards", entity="AMD", period="2026-11-01", value=16.0, unit="pct"),
        dict(fact_id="an_cards_amd_yoy", metric="steam_share_of_graphics_cards_yoy_change_like_for_like", entity="AMD", period="2026-11-01", value=-0.2, unit="pp"),
    ])
    sent = [f["fact_id"] for f in briefing.facts_for_model(facts)]
    assert "gpu_share.amd.2026-11.yoy_pp" not in sent and "an_cards_amd_yoy" in sent and "gpu_share.amd.2026-11" in sent
    bad = {"title": "t", "bullets": ["AMD held {{gpu_share.amd.2026-11}}, up {{gpu_share.amd.2026-11.yoy_pp}} on the year."], "body_md": ""}
    assert any("not comparable" in p for p in briefing.framing_problems(bad, facts))
    unlabelled = {"title": "t", "bullets": ["AMD held {{an_cards_amd}}, down {{an_cards_amd_yoy}} on the year."], "body_md": ""}
    assert any("like for like" in p for p in briefing.framing_problems(unlabelled, facts))
    good = {"title": "t", "bullets": ["AMD held {{an_cards_amd}}, down {{an_cards_amd_yoy}} on the year, like for like."], "body_md": ""}
    assert not [p for p in briefing.framing_problems(good, facts) if "like" in p or "comparable" in p]


def test_card_rise_is_framed_from_launch_not_only_from_the_low():
    h = dict(gpu_latest_pct=69.0, gpu_latest_month="2026-11", gpu_base_pct=3.0, cards=11, launch_pct=43.0, launch_from="2025-03",
             launch_to="2025-08", trough_pct=3.0, trough_month="2025-11", card_age_min=15, card_age_max=20)
    facts = briefing.memory_facts(h)
    ids = set(facts["fact_id"])
    assert {"an_mem_gpu_launch", "an_mem_gpu_trough", "an_mem_gpu_age_min", "an_mem_gpu_age_max"} <= ids
    assert "March 2025 to August 2025" in facts.set_index("fact_id").loc["an_mem_gpu_launch", "entity"]
    low_only = {"title": "t", "bullets": ["Across {{an_mem_gpu_cards}} cards the median was {{an_mem_gpu_latest}} over MSRP, against {{an_mem_gpu_base}} in late 2025."], "body_md": ""}
    assert any("launch premium" in p for p in briefing.framing_problems(low_only, facts))
    full = {"title": "t", "bullets": ["The {{an_mem_gpu_cards}} cards launched at a median of {{an_mem_gpu_launch}} over MSRP, fell to {{an_mem_gpu_base}} in late 2025 and were at {{an_mem_gpu_latest}} in November."], "body_md": ""}
    assert not any("launch premium" in p for p in briefing.framing_problems(full, facts))
    # Without the launch figure (older data), the old framing is still allowed.
    assert not any("launch premium" in p for p in briefing.framing_problems(low_only, briefing.memory_facts({k: v for k, v in h.items() if k != "launch_pct"})))


def test_markets_use_the_calendar_month_not_the_trailing_thirty_days():
    days = pd.bdate_range("2026-10-26", "2026-12-03")
    px = {"NVDA": lambda d: 100.0 if d < pd.Timestamp("2026-11-01") else 80.0 if d < pd.Timestamp("2026-12-01") else 60.0,
          "SOXX": lambda d: 200.0 if d < pd.Timestamp("2026-11-01") else 180.0}
    stock = pd.DataFrame([dict(ticker=t, trade_date=d, adj_close=f(d)) for t, f in px.items() for d in days])
    m = briefing.month_return_facts(stock, "2026-11").set_index("fact_id")
    assert round(m.loc["an_ret_nvda", "value"], 4) == -0.2 and round(m.loc["an_ret_soxx", "value"], 4) == -0.1   # December's fall is not in it
    assert briefing.month_return_facts(stock[stock["trade_date"] < "2026-12-01"], "2026-11").empty                # month not yet closed
    facts = pd.concat([m.reset_index(), pd.DataFrame([
        dict(fact_id="return_1m.nvda.2026-12-03", metric="total_return_1m", entity="NVDA", period="2026-12-03", value=-0.4, unit="ratio"),
        dict(fact_id="return_1m.soxx.2026-12-03", metric="total_return_1m", entity="SOXX", period="2026-12-03", value=-0.1, unit="ratio")])], ignore_index=True)
    rel = briefing.relative_return_facts(facts).set_index("fact_id")
    assert round(rel.loc["an_rel_nvda_vs_soxx_1m", "value"], 1) == -10.0
    sent = [f["fact_id"] for f in briefing.facts_for_model(facts)]
    assert "an_ret_nvda" in sent and not any(i.startswith("return_1m.") for i in sent)
    bad = {"title": "t", "bullets": ["NVIDIA fell {{return_1m.nvda.2026-12-03}}."], "body_md": ""}
    assert any("trailing-30-day" in p for p in briefing.framing_problems(bad, facts))


def _lint_facts():
    import pandas as pd
    from analytics import briefing
    rows = [briefing._fact("an_ret_nvda", briefing.CALENDAR_RETURN, "NVDA", "2026-11", -8.1, "pct", "prices"),
            briefing._fact("an_news_nvda_20261112", "company_event", "NVDA", "2026-11-12", 0, "text", "company release")]
    f = pd.DataFrame(rows)
    f["value"] = f["value"].astype(object)
    f.loc[f["fact_id"] == "an_news_nvda_20261112", "value"] = "NVIDIA said its chief executive resigned — a pivotal change"
    return f


def test_copy_lint_gates_the_briefing_but_not_quoted_sentences():
    from analytics import briefing
    facts = _lint_facts()
    clean = {"title": "November", "bullets": ["On November 12, {{an_news_nvda_20261112}}."],
             "body_md": "**Markets.** NVIDIA fell {{an_ret_nvda}} in November."}
    assert briefing.copy_problems(clean, facts) == []          # the em dash and "pivotal" sit inside a quoted fact
    bad = {**clean, "body_md": "**Markets.** It’s worth noting that NVIDIA fell {{an_ret_nvda}} — a pivotal month. "
                               "This could potentially matter."}
    got = " ".join(briefing.copy_problems(bad, facts))
    for rule in ("em-dash", "banned-word", "throat-clearing", "hedge-stack"):
        assert rule in got
    assert not briefing.check(bad, facts).ok


def test_quoted_sentences_are_marked_verbatim_in_the_page():
    from analytics import briefing
    facts = _lint_facts()
    doc = briefing.render({"title": "November", "bullets": ["On November 12, {{an_news_nvda_20261112}}."],
                           "body_md": "**Filings.** On November 12, {{an_news_nvda_20261112}}."}, facts)
    quote = "NVIDIA said its chief executive resigned — a pivotal change"
    assert f"<span data-verbatim>{quote}</span>" in doc["body_html"]
    assert doc["verbatim"] == [quote] and "\x02" not in doc["body_md"] + doc["bullets"][0] + doc["title"]


def test_the_drafter_prompt_and_template_pass_the_copy_lint():
    from analytics import briefing
    assert "rules out the retailer" not in briefing.SYSTEM and "as new cards often do" not in briefing.SYSTEM
    assert "No em dashes" in briefing.SYSTEM


def test_fell_to_a_level_is_not_a_direction_claim():
    import pandas as pd
    from analytics import briefing
    facts = pd.DataFrame([briefing._fact("an_mem_gpu_base", "premium", "basket", "2025-11", 3.0, "pct", "keepa"),
                          briefing._fact("an_ret_nvda", briefing.CALENDAR_RETURN, "NVDA", "2026-11", 8.0, "pct", "prices")])
    level = {"title": "November", "bullets": ["The premium fell to {{an_mem_gpu_base}}."], "body_md": "**A.** It fell back to {{an_mem_gpu_base}}."}
    assert briefing.check(level, facts).ok
    wrong = {**level, "body_md": "**A.** NVIDIA fell {{an_ret_nvda}}."}
    assert any("direction word" in p for p in briefing.check(wrong, facts).problems)


def test_briefing_quotes_no_single_card_price():
    """Drafts and briefings are files on the public data branch: a single card's Keepa price stays out of them."""
    from analytics import briefing
    f = pd.concat([_framing_facts(), pd.DataFrame([
        dict(fact_id="an_price_tracked_count", metric="gpus_tracked", value=30, unit="count", entity="all", period="2026-12-04", source="keepa"),
        dict(fact_id="an_news_x", metric="company_event", value="v", unit="label", entity="NVDA", period="2026-11-12", source="s")])], ignore_index=True)
    sent = {r["fact_id"] for r in briefing.facts_for_model(f)}
    assert not any(i.startswith("an_price_card_") for i in sent) and "an_price_tracked_count" in sent
    d = {"title": "t", "bullets": ["On November 12, {{an_news_x}}."], "body_md": "**Street prices.** Card A was {{an_price_card_a_vs_msrp}} over MSRP."}
    assert any("single card's price" in p for p in briefing.framing_problems(d, f))
    d["body_md"] = "**Street prices.** The site tracks {{an_price_tracked_count}} cards."
    assert briefing.framing_problems(d, f) == []
    moves = [dict(kind="price_move", entity="Card A", fact_ids=[]), dict(kind="share_shift", entity="AMD", fact_ids=[])]
    assert [a["kind"] for a in briefing.public_anomalies(moves)] == ["share_shift"]


def test_a_billed_call_that_fails_still_reports_its_cost(monkeypatch):
    """A cut-off or non-JSON answer was still paid for: its usage must reach the spend ledger."""
    from analytics import run as arun

    def client(stop, text):
        class Msg:
            stop_reason = stop
            usage = type("U", (), {"input_tokens": 1000, "output_tokens": 500})()
            content = [type("B", (), {"type": "text", "text": text})()]

        class Client:
            def __init__(self, mode):
                self.messages = self

            def create(self, **kw):
                return Msg()
        return Client

    monkeypatch.setattr(llm_auth, "available", lambda: ["api_key"])
    for stop, text in (("max_tokens", "{}"), ("end_turn", "not json")):
        monkeypatch.setattr(llm_auth, "client", client(stop, text))
        with pytest.raises(briefing.BilledFailure) as e:
            briefing._ask_claude("s", {})
        assert e.value.usage["output_tokens"] == 500
        status, passes = {}, {}
        arun._add_failed_call(status, passes, "draft_failed", e.value)
        assert passes["draft_failed"]["input_tokens"] == 1000 and status["usage"]["output_tokens"] == 500
    status, passes = {}, {}
    arun._add_failed_call(status, passes, "draft_failed", RuntimeError("network"))   # nothing billed, nothing logged
    assert passes == {} and status == {}
