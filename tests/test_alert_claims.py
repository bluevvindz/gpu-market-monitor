import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import alert  # noqa: E402


def test_failed_claim_is_named_in_the_alert():
    title, body, _ = alert.describe({"status": "failed", "claims": {"failed": [
        {"id": "home.dc-majority", "page": "index.astro", "quote": "With that mix", "detail": "share 45%"}]}})
    assert "claim: home.dc-majority" in title
    assert "nothing was published" in body and "share 45%" in body


def test_claims_report_turns_an_ok_run_into_an_alert(tmp_path, monkeypatch):
    (tmp_path / "run_report.json").write_text(json.dumps({"status": "ok"}))
    (tmp_path / "claims.json").write_text(json.dumps({"status": "failed", "failed": [
        {"id": "x", "page": "p", "quote": "q", "detail": "d"}]}))
    monkeypatch.setenv("GMM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLAIMS_REPORT", str(tmp_path / "claims.json"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    calls = []

    class R:
        status_code = 200

        def json(self):
            return []

    monkeypatch.setattr(alert, "gh", lambda method, path, **kw: calls.append((method, path, kw)) or R())
    monkeypatch.setattr(alert, "catalog_gap_issue", lambda *a: None)
    alert.main()
    opened = [kw["json"] for m, p, kw in calls if m == "POST" and p.endswith("/issues")]
    assert opened and "claim: x" in opened[0]["title"]


def test_held_run_is_named_in_the_alert():
    title, body, _ = alert.describe({"status": "failed", "held_reasons": ["step 'downstream' failure"]})
    assert "not published" in title and "downstream" in body


def test_critical_source_block_is_explained():
    _, body, _ = alert.describe({"status": "failed", "gate": "blocked",
                                 "blocked_by": {"critical_sources": ["edgar_companyfacts"]},
                                 "ingest": {"edgar_companyfacts": {"status": "failed", "critical": True, "error": "Timeout"}}})
    assert "critical source failed" in body and "edgar_companyfacts" in body
