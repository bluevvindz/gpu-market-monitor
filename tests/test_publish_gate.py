"""Audit item 03: a failed, timed-out or skipped required step must never publish.

The decision lives in scripts/publish_gate.py; pipeline.yml must route the commit, the display
cache, the site dispatch and the Healthchecks ping through it.
"""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import publish_gate as pg  # noqa: E402

OK = {s: "success" for s in pg.REQUIRED_STEPS}
GOOD = {"status": "ok", "gate": "passed", "published": True,
        "ingest": {"edgar_companyfacts": {"status": "ok"}, "steam_players": {"status": "not_due"}}}


def test_clean_run_publishes():
    assert pg.decide(OK, GOOD) == (True, [])


def test_degraded_and_partial_runs_still_publish():
    # Held sections keep their last verified data inside the export; non-critical failures alert only.
    rep = GOOD | {"status": "degraded", "gate": "partial",
                  "ingest": {"news": {"status": "failed", "critical": False}}}
    assert pg.decide(OK, rep)[0]


def test_not_due_source_with_cache_publishes():
    rep = GOOD | {"ingest": {"edgar_companyfacts": {"status": "not_due", "hours_since_success": 2.0}}}
    assert pg.decide(OK, rep)[0]


def test_skipped_claims_hold_the_run():
    # The space incident: the run step failed, so claims were skipped, and "!= failure" let it through.
    ok, why = pg.decide(OK | {"run": "failure", "claims": "skipped"}, GOOD | {"status": "failed"})
    assert not ok and "step 'claims' skipped" in why


def test_each_required_step_failing_or_skipped_holds():
    for step in pg.REQUIRED_STEPS:
        for outcome in ("failure", "skipped", "cancelled", None):
            ok, why = pg.decide(OK | {step: outcome}, GOOD)
            assert not ok, (step, outcome)


def test_timeout_without_report_holds():
    ok, why = pg.decide(OK | {"run": "failure"}, None)
    assert not ok and any("run_report" in w for w in why)


def test_critical_source_failure_holds_even_if_every_step_passed():
    rep = GOOD | {"status": "failed", "ingest": {"edgar_companyfacts": {"status": "failed", "critical": True}}}
    ok, why = pg.decide(OK, rep)
    assert not ok and any("edgar_companyfacts" in w for w in why)


def test_blocked_gate_or_missing_export_holds():
    assert not pg.decide(OK, GOOD | {"gate": "blocked"})[0]
    assert not pg.decide(OK, GOOD | {"published": False})[0]


def test_main_writes_outputs(tmp_path, monkeypatch):
    (tmp_path / "run_report.json").write_text(json.dumps(GOOD))
    out, dec = tmp_path / "out", tmp_path / "dec.json"
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("PUBLISH_DECISION", str(dec))
    for s in pg.REQUIRED_STEPS:
        monkeypatch.setenv(f"OUTCOME_{s.upper()}", "success")
    monkeypatch.setenv("OUTCOME_CLAIMS", "skipped")
    assert pg.main([]) == 0
    assert "publish=false" in out.read_text()
    assert json.loads(dec.read_text())["publish"] is False


def test_snapshot_check_for_the_site(tmp_path):
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_text(json.dumps(GOOD))
    bad.write_text(json.dumps(GOOD | {"status": "failed"}))
    assert pg.main(["--snapshot", str(good)]) == 0
    assert pg.main(["--snapshot", str(bad)]) == 1
    assert pg.main(["--snapshot", str(tmp_path / "missing.json")]) == 1


def _steps(name):
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
    return {s.get("name"): s for job in doc["jobs"].values() for s in job.get("steps", [])}


def test_pipeline_routes_every_publish_path_through_the_gate():
    steps = _steps("pipeline.yml")
    assert "steps.gate.outputs.publish == 'true'" in steps["Commit data snapshot"]["if"]
    assert "steps.gate.outputs.publish == 'true'" in steps["Save site display files"]["if"]
    assert "steps.claims.outcome != 'failure'" not in yaml.safe_dump(steps)
    gate_env = steps["Publish decision"]["env"]
    for s in pg.REQUIRED_STEPS:
        assert f"steps.{s}.outcome" in gate_env[f"OUTCOME_{s.upper()}"]
    ids = {s.get("id") for s in steps.values()}
    assert set(pg.REQUIRED_STEPS) <= ids
    dispatch = steps["Rebuild the site and schedule the next run"]["run"]
    assert "data_sha" in dispatch and 'if [ -s "$RUNNER_TEMP/data_sha" ]' in dispatch
    assert "steps.gate.outputs.publish" in steps["Ping Healthchecks (result)"]["run"]


def test_site_builds_the_pinned_snapshot_and_checks_it():
    steps = _steps("site.yml")
    assert "DATA_SHA" in steps["Check out the data snapshot into ./data"]["run"]
    assert "--snapshot" in steps["Require a validated snapshot"]["run"]
    restore = steps["Restore display-only price files"]["with"]
    assert "inputs.display_run" in restore["key"]


def test_cli_does_not_export_when_a_critical_source_failed(tmp_path, monkeypatch):
    """The source timed out but dbt still builds from yesterday's raw data: nothing may be exported."""
    import argparse

    from gmm import cli, completeness, verify
    from gmm import export as exp
    from gmm import load as ld
    from gmm import transform as tr
    from gmm.sources import earnings_releases

    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "ingest", lambda *a: {
        "edgar_companyfacts": {"status": "failed", "critical": True, "error": "ReadTimeout"},
        "steam_survey": {"status": "ok", "rows": 10}})
    monkeypatch.setattr(cli, "purge_keepa_if_due", lambda: None)
    monkeypatch.setattr(cli, "stale_sources", lambda: [])
    monkeypatch.setattr(cli, "catalog_gaps", lambda: {})
    monkeypatch.setattr(earnings_releases, "reparse_stored", lambda: 0)
    monkeypatch.setattr(ld, "load", lambda: {})
    monkeypatch.setattr(ld, "target", lambda: "duckdb")
    monkeypatch.setattr(completeness, "check", lambda _: [])
    monkeypatch.setattr(tr, "build", lambda: {"ok": True})
    exported = []
    monkeypatch.setattr(exp, "export", lambda **kw: exported.append(kw) or {})
    monkeypatch.setattr(exp, "write_status", lambda r: None)
    monkeypatch.setattr(verify, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not verify")))
    args = argparse.Namespace(only=None, force=False, offline=True, no_publish=False)
    assert cli.cmd_run(args) == 1
    report = json.loads((tmp_path / "run_report.json").read_text())
    assert not exported and report["published"] is False and report["gate"] == "blocked"
    assert report["blocked_by"] == {"critical_sources": ["edgar_companyfacts"]}
    assert not pg.decide(OK, report)[0]
