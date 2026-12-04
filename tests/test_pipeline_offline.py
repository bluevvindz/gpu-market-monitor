"""End-to-end: fixtures -> ingest -> load -> dbt build -> gate -> export."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("dbt") is None, reason="dbt not installed")


def run(tmp_path, *extra):
    import os
    env = {**os.environ, "GMM_DATA_DIR": str(tmp_path / "data"), "GMM_WAREHOUSE": str(tmp_path / "wh" / "gmm.duckdb")}
    env.pop("NEON_DATABASE_URL", None)
    return subprocess.run([sys.executable, "-m", "gmm", "run", "--offline", "--force", *extra],
                          env=env, capture_output=True, text=True)


def test_offline_run_publishes_contract(tmp_path):
    p = run(tmp_path)
    assert p.returncode == 0, p.stdout[-3000:] + p.stderr[-2000:]
    pub = tmp_path / "data" / "public" / "v1"
    manifest = json.loads((pub / "manifest.json").read_text())
    names = {d["name"] for d in manifest["datasets"]}
    assert {"gpu_vendor_share_monthly", "company_quarterly", "hyperscaler_capex_quarterly",
            "segment_revenue_quarterly", "price_indexes_monthly"} <= names
    # Yahoo / Stooq prices are used, never redistributed.
    assert "stock_prices_daily" not in names and not list(pub.glob("stock_prices_daily.*"))
    assert not (tmp_path / "data" / "raw" / "prices_daily").exists()
    # A source switched off in config/sources.yml (steam_players) leaves the data-health table.
    status = {r["source"] for r in json.loads((pub / "source_status.json").read_text())["data"]}
    assert status and "steam_players" not in status
    facts = json.loads((pub / "facts.json").read_text())["data"]
    ids = [f["fact_id"] for f in facts]
    assert len(ids) == len(set(ids)), "fact ids must be unique"
    assert any(i.startswith("gpu_share.nvidia.") for i in ids)
    report = json.loads((tmp_path / "data" / "run_report.json").read_text())
    assert report["gate"] == "passed" and report["published"]
    # The fixture's FY2024 10-K swaps Q3 2024 and Q3 2023 (Amazon's FY2012 10-K swapped 2012 and 2011):
    # the original 10-Q figure must stand.
    cq = json.loads((pub / "company_quarterly.json").read_text())["data"]
    amzn = {r["calendar_quarter"][:10]: r["revenue"] for r in cq if r["ticker"] == "AMZN"}
    assert amzn["2023-07-01"] == 9200 and amzn["2024-07-01"] == 10200


def test_failing_data_test_blocks_publish(tmp_path):
    # Corrupt the survey so a month sums to >100%: the gate must hold publishing.
    fx = Path(__file__).parent / "fixtures" / "steam_videocard.html"
    original = fx.read_text()
    try:
        fx.write_text(original.replace("20.00%", "99.00%").replace(">3.90%", ">93.90%"))
        p = run(tmp_path)
    finally:
        fx.write_text(original)
    assert p.returncode == 1
    report = json.loads((tmp_path / "data" / "run_report.json").read_text())
    assert report["gate"] == "blocked" and not report["published"]
    assert not (tmp_path / "data" / "public" / "v1" / "manifest.json").exists()
    status = json.loads((tmp_path / "data" / "public" / "v1" / "status.json").read_text())
    assert status["run_status"] == "failed"


def test_failed_verification_holds_section_at_last_verified_version(tmp_path):
    # First run publishes verified data.
    assert run(tmp_path).returncode == 0
    pub = tmp_path / "data" / "public" / "v1"
    before = (pub / "company_quarterly.json").read_text()
    # Second run: a golden figure disagrees with the data (as Intel's Q4 2023 did).
    bad = tmp_path / "golden_bad.csv"
    src = (Path(__file__).parent / "fixtures" / "golden_offline.csv").read_text()
    bad.write_text(src.replace("company_quarterly,NVDA,,2025-10-01,revenue,7300,", "company_quarterly,NVDA,,2025-10-01,revenue,9999,"))
    import os
    os.environ["GMM_GOLDEN_FILE"] = str(bad)
    try:
        p = run(tmp_path)
    finally:
        del os.environ["GMM_GOLDEN_FILE"]
    assert p.returncode == 0, p.stdout[-3000:]
    report = json.loads((tmp_path / "data" / "run_report.json").read_text())
    assert report["gate"] == "partial" and report["status"] == "degraded"
    assert report["verification"]["held"] == ["revenue"]
    ver = json.loads((pub / "verification.json").read_text())
    assert ver["sections"]["revenue"]["status"] == "held" and ver["sections"]["share"]["status"] == "ok"
    # Revenue files untouched; other sections still refresh.
    assert (pub / "company_quarterly.json").read_text() == before
    manifest = {d["name"]: d for d in json.loads((pub / "manifest.json").read_text())["datasets"]}
    assert manifest["company_quarterly"].get("held") and not manifest["gpu_vendor_share_monthly"].get("held")
