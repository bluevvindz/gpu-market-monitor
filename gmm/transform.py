"""Run dbt against the active target and summarise results."""
from __future__ import annotations

import json
import os
import subprocess
from urllib.parse import unquote, urlparse

from gmm.core import REPO_ROOT, log
from gmm.load import target, warehouse_path

DBT_DIR = REPO_ROOT / "transform"


def dbt_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GMM_DBT_TARGET"] = target()
    env["GMM_WAREHOUSE"] = str(warehouse_path())
    env.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
    if target() == "neon":
        u = urlparse(os.environ["NEON_DATABASE_URL"])
        env.update({"NEON_HOST": u.hostname or "", "NEON_PORT": str(u.port or 5432),
                    "NEON_USER": unquote(u.username or ""), "NEON_PASSWORD": unquote(u.password or ""),
                    "NEON_DBNAME": (u.path or "/postgres").lstrip("/") or "postgres"})
        if "sslmode=disable" in (u.query or ""):
            env["NEON_SSLMODE"] = "disable"
    return env


def run_dbt(*args: str) -> subprocess.CompletedProcess:
    cmd = ["dbt", *args, "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    log.info("running %s", " ".join(cmd))
    return subprocess.run(cmd, env=dbt_env(), cwd=DBT_DIR, text=True, capture_output=True)


def summarize(results_path) -> dict:
    data = json.loads(results_path.read_text())
    out = {"errors": [], "warnings": [], "passed": 0, "models": 0, "tests": 0}
    for r in data.get("results", []):
        uid, status = r.get("unique_id", ""), r.get("status")
        kind = uid.split(".")[0]
        if kind == "model":
            out["models"] += 1
        if kind == "test":
            out["tests"] += 1
        if status in ("error", "fail", "runtime error"):
            out["errors"].append({"node": uid, "status": status, "message": (r.get("message") or "")[:500],
                                  "failures": r.get("failures")})
        elif status == "warn":
            out["warnings"].append({"node": uid, "message": (r.get("message") or "")[:300],
                                    "failures": r.get("failures")})
        else:
            out["passed"] += 1
    return out


def build() -> dict:
    proc = run_dbt("build")
    tail = "\n".join(proc.stdout.splitlines()[-40:])
    results = DBT_DIR / "target" / "run_results.json"
    summary = summarize(results) if results.exists() else {"errors": [{"node": "dbt", "message": tail}],
                                                             "warnings": [], "passed": 0}
    summary["ok"] = proc.returncode == 0 and not summary["errors"]
    summary["target"] = target()
    if not summary["ok"]:
        log.error("dbt build failed:\n%s\n%s", tail, proc.stderr[-2000:])
    else:
        log.info("dbt build ok: %s models, %s tests, %s warnings",
                 summary.get("models"), summary.get("tests"), len(summary["warnings"]))
    return summary
