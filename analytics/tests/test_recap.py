import json

import pandas as pd
import pytest

from analytics import briefing, export, llm_auth, recap

NOW = pd.Timestamp("2026-12-05T12:00", tz="UTC")


def facts(releases=("NVDA|2026-10-26",)):
    rows = [
        briefing._fact("an_cards_nvidia", "discrete_share", "NVIDIA", "2026-11-01", 72.4, "pct", "Steam"),
        briefing._fact("an_cards_nvidia_mom", "discrete_share_mom_pp", "NVIDIA", "2026-11-01", 0.6, "pp", "Steam"),
        briefing._fact("an_cards_amd_mom", "discrete_share_mom_pp", "AMD", "2026-11-01", -0.1, "pp", "Steam"),
        briefing._fact("an_mem_gpu_latest", "gpu_premium_median", "cards", "2026-11", 69.0, "pct", "Keepa"),
        briefing._fact("an_price_rtx_5080", "street_price", "RTX 5080", "2026-11-30", 1979.0, "usd", "Keepa"),
        briefing._fact("an_ret_nvda", "total_return_calendar_month", "NVIDIA", "2026-11", -4.2, "pct", "Stooq"),
    ]
    for r in releases:
        t, q = r.split("|")
        rows.append(briefing._fact(f"an_release_{t.lower()}_{q}_filed", "release_date", t, q, "November 19, 2026", "label", "8-K"))
    return pd.DataFrame(rows)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(export, "OUT", tmp_path / "public" / "analytics")
    monkeypatch.setattr(export, "STATE", tmp_path / "state")
    monkeypatch.setenv("GMM_PRIVATE_DIR", str(tmp_path / "private"))
    monkeypatch.setattr(llm_auth, "available", lambda: ["api_key"])
    spend = []
    return {"spend": spend, "record": lambda *a: spend.append(a)}


def asker(*bullets_seq):
    calls = []
    seq = list(bullets_seq)
    def ask(system, payload):
        calls.append(payload)
        return {"bullets": seq.pop(0) if seq else seq_last[0]}, "api_key", {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01}
    seq_last = [bullets_seq[-1]]
    ask.calls = calls
    return ask


def ok_critique(doc, facts, month):
    return {"verdict": "pass", "issues": [], "summary": "fine", "_usage": {"input_tokens": 5, "output_tokens": 2, "cost_usd": 0.005}}


def test_first_run_publishes_and_records_spend(env):
    ask = asker(["NVIDIA's share of the cards Steam names rose {{an_cards_nvidia_mom}} to {{an_cards_nvidia}} in November."])
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)
    assert out["status"] == "published"
    doc = json.loads((export.OUT / "recap.json").read_text())
    assert doc["bullets"][0].startswith("NVIDIA's share of the cards Steam names rose 0.6")
    assert doc["trigger"] == "monthly"
    assert len(env["spend"]) == 1
    # Per-card prices, returns and forecasts are never offered to the model.
    sent = {f["fact_id"] for f in ask.calls[0]["FACTS"]}
    assert "an_price_rtx_5080" not in sent and "an_ret_nvda" not in sent
    # Same month, same releases: nothing to do.
    assert recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)["status"] == "up to date"


def test_new_earnings_release_triggers(env):
    ask = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)
    out = recap.run(facts(("NVDA|2026-10-26", "AMD|2026-09-27")), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)
    assert out["trigger"] == "earnings" and out["status"] == "published"


def test_failed_checks_keep_the_last_recap(env):
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)
    before = (export.OUT / "recap.json").read_text()
    # Typed number, causal claim and verdict language, twice: held.
    bad = asker(["Card prices rose 69% because of the AI squeeze."])
    out = recap.run(facts(), "2026-12", 0.0, env["record"], now=NOW, ask=bad, critique=ok_critique)
    assert out["status"].startswith("held")
    assert any("number typed" in p for p in out["problems"])
    assert any("causal" in p for p in out["problems"])
    assert any("verdict language" in p for p in out["problems"])
    assert (export.OUT / "recap.json").read_text() == before
    # It waits before retrying, then stops after the attempt cap.
    assert recap.run(facts(), "2026-12", 0.0, env["record"], now=NOW + pd.Timedelta(hours=1), ask=bad, critique=ok_critique)["status"] == "held: waiting to retry"
    for h in (21, 42):
        recap.run(facts(), "2026-12", 0.0, env["record"], now=NOW + pd.Timedelta(hours=h), ask=bad, critique=ok_critique)
    assert "attempts failed" in recap.run(facts(), "2026-12", 0.0, env["record"], now=NOW + pd.Timedelta(hours=70), ask=bad, critique=ok_critique)["status"]


def test_sceptic_blocker_holds(env):
    ask = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    block = lambda d, f, m: {"verdict": "revise", "issues": [{"quote": "x", "problem": "overclaims", "severity": "blocker"}], "summary": "", "_usage": {}}  # noqa: E731
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=block)
    assert out["status"].startswith("held") and not (export.OUT / "recap.json").exists()


def test_budget_and_sign_in(env, monkeypatch):
    ask = asker(["x {{an_cards_nvidia}}"])
    assert "budget" in recap.run(facts(), "2026-11", briefing.MONTHLY_BUDGET_USD, env["record"], now=NOW, ask=ask, critique=ok_critique)["status"]
    monkeypatch.setattr(llm_auth, "available", lambda: [])
    assert "sign-in" in recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)["status"]
    assert ask.calls == []


def test_recap_state_is_private_and_public_problems_carry_no_values(env, tmp_path):
    bad = asker(["NVIDIA's share rose to {{an_cards_nvidia}}, and it will likely keep climbing."])
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=bad, critique=ok_critique)
    assert out["status"].startswith("held")
    assert not (export.STATE / recap.STATE_NAME).exists()
    assert (tmp_path / "private" / "analytics" / recap.STATE_NAME).exists()
    assert not any(ch.isdigit() for p in out["problems"] for ch in p)


@pytest.mark.parametrize("bullet, expect", [
    ("NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} and will likely keep climbing into 2027.", "forward-looking"),
    ("Card prices at {{an_mem_gpu_latest}} in November suggest the AI build-out is reaching gamers.", "verdict language"),
    ("NVIDIA's share moved {{an_cards_nvidia_mom}} in November, a sign of AI demand.", "verdict language"),
    ("NVIDIA's share of the cards Steam names rose to {{an_cards_nvidia}} in November.", "no change fact"),
    ("AMD's share of the cards Steam names moved {{an_cards_amd_mom}} in November.", "sampling noise"),
    ("x" * 250 + " {{an_cards_nvidia}}", "characters"),
])
def test_recap_gates(bullet, expect):
    assert any(expect in p for p in recap.recap_problems({"bullets": [bullet]}, recap.recap_facts(facts())))


def test_malformed_bullets_and_guidance():
    f = recap.recap_facts(facts())
    assert recap.recap_problems({"bullets": "abc"}, f) == ["bullets must be a list of non-empty strings"]
    g = pd.concat([f, pd.DataFrame([briefing._fact("an_release_nvda_q_guide_mid", "next_quarter_revenue_guidance_midpoint", "NVDA", "2026-10-26", 6.5e10, "usd", "8-K")])])
    ok = "NVIDIA expects revenue of about {{an_release_nvda_q_guide_mid}} next quarter, its own guidance."
    assert not any("forward-looking" in p for p in recap.recap_problems({"bullets": [ok]}, g))


def test_exhausted_month_does_not_block_a_new_release(env):
    bad = asker(["Card prices rose 69% because of the AI squeeze."])
    for h in (0, 21, 42):
        recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW + pd.Timedelta(hours=h), ask=bad, critique=ok_critique)
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    out = recap.run(facts(("NVDA|2026-10-26", "AMD|2026-09-27")), "2026-11", 0.0, env["record"], now=NOW + pd.Timedelta(hours=70), ask=good, critique=ok_critique)
    assert out["trigger"] == "earnings" and out["status"] == "published"


def test_corrupt_previous_recap_is_ignored(env):
    export.OUT.mkdir(parents=True, exist_ok=True)
    (export.OUT / "recap.json").write_text("{not json")
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    assert recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)["status"] == "published"


def test_sceptic_error_is_labelled(env):
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    def boom(*a):
        raise RuntimeError("api down")
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=boom)
    assert any("sceptic unavailable" in p for p in out["problems"])


@pytest.mark.parametrize("bullet, expect", [
    ("NVIDIA's share of the cards Steam names rose {{an_cards_nvidia}} in November.", "claims a move"),
    ("NVIDIA's share of the cards Steam names jumped to a record {{an_cards_nvidia}}.", "claims a move"),
    ("Card prices may keep rising into 2027 from {{an_mem_gpu_latest}}.", "forward-looking"),
    ("NVIDIA guided to {{an_release_nvda_q_guide_mid}} next quarter and card prices will likely keep rising.", "forward-looking"),
    ("NVIDIA's share was {{an_cards_nvidia}}, higher than in the last note.", "last note"),
    ("Card prices at {{an_mem_gpu_latest}} show AI demand spilling into consumer cards.", "verdict language"),
])
def test_recap_gates_round_two(bullet, expect):
    f = pd.concat([recap.recap_facts(facts()), pd.DataFrame([briefing._fact("an_release_nvda_q_guide_mid", "next_quarter_revenue_guidance_midpoint", "NVDA", "2026-10-26", 6.5e10, "usd", "8-K")])])
    assert any(expect in p for p in recap.recap_problems({"bullets": [bullet]}, f))


def test_plain_factual_bullets_pass():
    f = pd.concat([recap.recap_facts(facts()), pd.DataFrame([
        briefing._fact("an_release_nvda_q_revenue", "reported_revenue_press_release", "NVDA", "2026-10-26", 5.7e10, "usd", "8-K"),
        briefing._fact("an_release_nvda_q_revenue_yoy", "reported_revenue_yoy", "NVDA", "2026-10-26", 62.0, "pct", "8-K")])])
    for b in ["NVIDIA reported revenue of {{an_release_nvda_q_revenue}} for the quarter ended October, up {{an_release_nvda_q_revenue_yoy}} on a year earlier.",
              "NVIDIA's share of the cards Steam names rose {{an_cards_nvidia_mom}} to {{an_cards_nvidia}} in November, staying well ahead of AMD."]:
        assert recap.recap_problems({"bullets": [b]}, f) == [], b


def test_attempt_cap_holds_across_alternating_triggers(env):
    bad = asker(["Card prices rose 69% because of the AI squeeze."])
    two = facts(("NVDA|2026-10-26", "AMD|2026-09-27"))
    calls = 0
    for h in range(0, 400, 21):
        before = len(bad.calls)
        recap.run(two if h > 60 else facts(), "2026-11", 0.0, env["record"], now=NOW + pd.Timedelta(hours=h), ask=bad, critique=ok_critique)
        calls += len(bad.calls) > before
    assert calls <= 2 * recap.MAX_ATTEMPTS


def test_ten_q_after_a_release_is_not_a_second_trigger(env):
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)
    tenq = facts(()).pipe(lambda f: pd.concat([f, pd.DataFrame([briefing._fact("an_rev_nvda_dc_yoy", "segment_revenue_yoy", "NVDA Data Center", "2026-07-01", 60.0, "pct", "sec")])]))
    assert recap.run(tenq, "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)["status"] == "up to date"


def test_billed_failure_is_recorded(env):
    class Billed(Exception):
        def __init__(self):
            super().__init__("cut off")
            self.usage = {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.02}
    def ask(system, payload):
        raise Billed()
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)
    assert out["status"].startswith("held") and env["spend"] and env["spend"][0][2]["cost_usd"] == 0.02


def test_doubled_unit_is_rejected_and_a_shown_note_with_one_is_redone(env):
    f = recap.recap_facts(facts())
    assert any("doubled" in p for p in recap.recap_problems({"bullets": ["NVIDIA's share of the cards Steam names moved {{an_cards_nvidia_mom}} points in November."]}, f))
    assert recap.rendered_problems(["Intel was up 0.5 percentage points points on a year earlier."])
    assert recap.rendered_problems(["It was the the same."])
    assert not recap.rendered_problems(["Intel was up 0.5 percentage points on a year earlier."])
    good = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)
    doc = json.loads((export.OUT / "recap.json").read_text())
    doc["bullets"] = ["Intel was up 0.5 percentage points points on a year earlier."]
    (export.OUT / "recap.json").write_text(json.dumps(doc))
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=good, critique=ok_critique)
    assert out["status"] == "published" and "points points" not in (export.OUT / "recap.json").read_text()


def block_once():
    calls = []
    def critique(doc, facts, month):
        calls.append(doc)
        if len(calls) == 1:
            return {"verdict": "revise", "issues": [{"quote": "x", "problem": "overclaims", "severity": "blocker"}], "summary": "", "_usage": {}}
        return ok_critique(doc, facts, month)
    critique.calls = calls
    return critique


def test_sceptic_blocker_gets_one_revision(env):
    # Before Dec 13 2026 a blocker ended the attempt: three attempts failed in a row and a stale note stayed up.
    ask = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."],
                ["NVIDIA's share of the cards Steam names rose {{an_cards_nvidia_mom}} in November."])
    crit = block_once()
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=crit)
    assert out["status"] == "published" and len(crit.calls) == 2
    assert ask.calls[1]["SCEPTIC_PROBLEMS"] and "REJECTED_DRAFT" in ask.calls[1]
    doc = json.loads((export.OUT / "recap.json").read_text())
    assert doc["bullet_fact_ids"] == [["an_cards_nvidia_mom"]]


def test_revision_that_fails_the_checks_holds(env):
    ask = asker(["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."],
                ["Card prices rose 69% because of the AI squeeze."])
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=block_once())
    assert out["status"].startswith("held") and any("number typed" in p for p in out["problems"])
    assert not (export.OUT / "recap.json").exists()


def _publish(env, bullets):
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=asker(bullets), critique=ok_critique)
    return json.loads((export.OUT / "recap.json").read_text())


def test_note_citing_a_withdrawn_figure_comes_down_before_any_redraft(env, monkeypatch):
    # Dec 2026: Intel's like-for-like card share became blank after the Steam name fix, but the home page
    # still said it rose 0.5 points. A legacy note (no per-bullet ids) comes down whole.
    doc = _publish(env, ["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    doc.pop("bullet_fact_ids")
    doc["cited_fact_ids"] = ["an_cards_nvidia", "an_cards_intel_yoy"]
    (export.OUT / "recap.json").write_text(json.dumps(doc))
    monkeypatch.setattr(llm_auth, "available", lambda: [])   # no model: the withdrawal must not depend on a redraft
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=asker(["x"]), critique=ok_critique)
    assert "sign-in" in out["status"]
    after = json.loads((export.OUT / "recap.json").read_text())
    assert after["bullets"] == [] and after["withdrawn"]["bullets"] == 1


def test_only_the_bullet_citing_a_withdrawn_figure_comes_down(env, monkeypatch):
    doc = _publish(env, ["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November.",
                         "NVIDIA's share of the cards Steam names rose {{an_cards_nvidia_mom}} in November."])
    doc["bullet_fact_ids"][1] = ["an_cards_intel_yoy"]
    doc["cited_fact_ids"] = ["an_cards_intel_yoy", "an_cards_nvidia"]
    (export.OUT / "recap.json").write_text(json.dumps(doc))
    monkeypatch.setattr(llm_auth, "available", lambda: [])
    recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=asker(["x"]), critique=ok_critique)
    after = json.loads((export.OUT / "recap.json").read_text())
    assert len(after["bullets"]) == 1 and after["bullets"][0].startswith("NVIDIA") and after["cited_fact_ids"] == ["an_cards_nvidia"]


def test_withdrawn_note_is_redrafted_without_the_old_bullets(env):
    doc = _publish(env, ["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    doc["cited_fact_ids"] = ["an_cards_intel_yoy"]
    doc.pop("bullet_fact_ids")
    (export.OUT / "recap.json").write_text(json.dumps(doc))
    ask = asker(["NVIDIA's share of the cards Steam names rose {{an_cards_nvidia_mom}} in November."])
    out = recap.run(facts(), "2026-11", 0.0, env["record"], now=NOW, ask=ask, critique=ok_critique)
    assert out["status"] == "published" and ask.calls[0]["PREVIOUS"] is None
    after = json.loads((export.OUT / "recap.json").read_text())
    assert "withdrawn" not in after and after["cited_fact_ids"] == ["an_cards_nvidia_mom"]


def test_withdraw_stale_handles_duplicate_ids_and_runs_without_a_model(env):
    doc = _publish(env, ["NVIDIA's share of the cards Steam names was {{an_cards_nvidia}} in November."])
    f = pd.concat([facts(), facts()])   # duplicated ids must not crash
    assert recap.withdraw_stale(f, NOW)["bullets"] == doc["bullets"]
    doc["cited_fact_ids"] = ["an_cards_intel_yoy"]
    doc.pop("bullet_fact_ids")
    (export.OUT / "recap.json").write_text(json.dumps(doc))
    assert recap.withdraw_stale(f, NOW)["bullets"] == []


def _seg_facts():
    return pd.DataFrame([
        briefing._fact("an_rev_nvda_data_center", "segment_revenue", "NVDA Data Center", "2026-07-01", 107.61e9, "usd", "sec"),
        briefing._fact("an_rev_nvda_data_center_yoy", "segment_revenue_yoy", "NVDA Data Center", "2026-07-01", 110.1, "pct", "sec"),
        briefing._fact("an_rev_nvda_data_center_quarter", "segment_revenue_quarter_label", "NVDA Data Center", "2026-07-01",
                       "the quarter ended October 25, 2026", "label", "sec")])


def test_segment_revenue_is_dated_by_the_company_quarter_end():
    # Dec 13 2026: the note called NVIDIA's quarter ended Oct 25 "the July to September 2026 quarter".
    f = _seg_facts()
    good = "NVIDIA data center revenue for {{an_rev_nvda_data_center_quarter}} was {{an_rev_nvda_data_center}}, up {{an_rev_nvda_data_center_yoy}} on a year earlier."
    bad = "NVIDIA data center revenue for the July to September 2026 quarter was {{an_rev_nvda_data_center}}, up {{an_rev_nvda_data_center_yoy}} on a year earlier."
    assert recap.recap_problems({"bullets": [good]}, f) == []
    probs = recap.recap_problems({"bullets": [bad]}, f)
    assert any("calendar months" in p for p in probs) and any("_quarter" in p for p in probs)
    assert recap.rendered_problems(["NVIDIA data center revenue for the July to September 2026 quarter was $107.6 billion."])
    assert briefing.render({"title": "t", "bullets": [good], "body_md": ""}, f)["bullets"][0].startswith(
        "NVIDIA data center revenue for the quarter ended October 25, 2026 was $107.6 billion")


def test_build_facts_labels_each_segment_with_its_own_quarter_end():
    share = pd.DataFrame([{"month": "2026-11-01", "vendor": "NVIDIA", "share_pct": 71.5, "mom_change_pp": 0.1, "yoy_change_pp": 0.2}])
    seg = pd.DataFrame([{"ticker": "NVDA", "segment": "Data Center", "calendar_quarter": "2026-07-01", "period_end": "2026-10-25",
                         "revenue": 107.61e9, "revenue_yoy": 1.101}])
    f = briefing.build_facts(share, None, None, None, seg).set_index("fact_id")
    assert f.loc["an_rev_nvda_data_center_quarter", "value"] == "the quarter ended October 25, 2026"


def test_quarter_span_rule_is_narrow_and_labels_next_to_direction_words_dont_crash():
    assert recap.rendered_problems(["Revenue for the July-September quarter was $1 billion."])
    assert not recap.rendered_problems(["NVIDIA's share rose 0.3 points from October to November."])
    assert not recap.rendered_problems(["Card premiums are measured against September to November 2025."])
    f = _seg_facts()
    b = "NVIDIA data center revenue was up in {{an_rev_nvda_data_center_quarter}}, at {{an_rev_nvda_data_center}}, {{an_rev_nvda_data_center_yoy}} on a year earlier."
    recap.recap_problems({"bullets": [b]}, f)   # used to raise TypeError comparing a label with 0
