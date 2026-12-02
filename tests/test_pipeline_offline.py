"""End-to-end: fixtures -> ingest -> load -> dbt build -> gate -> export."""
import json
import shutil
import subprocess
import sys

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
            "segment_revenue_quarterly", "price_indexes_monthly", "stock_prices_daily"} <= names
    facts = json.loads((pub / "facts.json").read_text())["data"]
    ids = [f["fact_id"] for f in facts]
    assert len(ids) == len(set(ids)), "fact ids must be unique"
    assert any(i.startswith("gpu_share.nvidia.") for i in ids)
    report = json.loads((tmp_path / "data" / "run_report.json").read_text())
    assert report["gate"] == "passed" and report["published"]


def test_failing_data_test_blocks_publish(tmp_path):
    # Corrupt the survey so a month sums to >100%: the gate must hold publishing.
    from pathlib import Path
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
