import json

import pytest

from gmm import completeness


@pytest.fixture
def cfg(monkeypatch):
    sources = {"prices": {"enabled": True}, "bls": {"enabled": True}, "steam_players": {"enabled": False},
               "keepa": {"enabled": True, "terminated_on": "2026-12-01"}}
    monkeypatch.setattr(completeness, "load_sources_config", lambda: sources)
    monkeypatch.delenv("GMM_ACCEPT_DROPS", raising=False)
    monkeypatch.setattr(completeness, "ever_succeeded", lambda s: s != "bls")


def test_zero_rows_from_an_enabled_source_fails(cfg):
    probs = completeness.check({"prices_daily": 0, "bls_series": 10}, previous={"prices_daily": 41961})
    assert [p["table"] for p in probs] == ["prices_daily"]
    assert "41,961" in probs[0]["detail"]


def test_zero_rows_fail_even_when_the_last_run_also_had_zero(cfg):
    assert completeness.check({"prices_daily": 0}, previous={"prices_daily": 0})


def test_a_source_that_never_delivered_may_be_empty(cfg):
    assert completeness.check({"bls_series": 0}, previous={}) == []


def test_sharp_drop_fails_small_drop_passes(cfg):
    assert completeness.check({"bls_series": 70}, previous={"bls_series": 100})
    assert not completeness.check({"bls_series": 80}, previous={"bls_series": 100})


def test_disabled_terminated_unknown_and_accepted_tables_are_skipped(cfg, monkeypatch):
    counts = {"steam_players": 0, "keepa_prices": 0, "pipeline_state": 0, "mystery": 0, "prices_daily": 0}
    monkeypatch.setenv("GMM_ACCEPT_DROPS", "prices_daily")
    assert completeness.check(counts, previous={}) == []


def test_baseline_is_the_last_published_run(tmp_path, monkeypatch):
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path))
    rows = [{"published": True, "status": "ok", "load": {"bls_series": 100}},
            {"published": True, "status": "degraded", "load": {"bls_series": 120}},
            {"published": False, "status": "failed", "load": {"bls_series": 5}}]
    (tmp_path / "run_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    assert completeness.last_good_counts() == {"bls_series": 120}


def test_alert_names_the_shrunken_table():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("alert", Path(__file__).parents[1] / "scripts" / "alert.py")
    alert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(alert)
    report = {"status": "failed", "gate": "blocked", "dbt": {"ok": False, "errors": []},
              "completeness": [{"table": "prices_daily", "detail": "raw table `prices_daily` loaded 0 rows"}]}
    title, body, _ = alert.describe(report)
    assert "incomplete: prices_daily" in title
    assert "raw data shrank" in body and "loaded 0 rows" in body
