"""Decide whether a pipeline run may publish: push the data branch, save the display-only price
cache and rebuild the site.

A run publishes only when every required step explicitly succeeded. A skipped step counts as not
succeeding. On 2026-12-11 the space site's pipeline timed out on a critical source, its claim
guards were skipped because of that, and the commit step (which only checked "claims did not
fail") pushed the snapshot anyway. This repo had the same condition. Here a skip blocks.

The workflow passes each step's outcome as an env var (OUTCOME_<STEP>) and the run's own report.
Prints the decision, writes `publish=true|false` and `reason=...` to $GITHUB_OUTPUT, and saves
{"publish": ..., "reasons": [...]} to $PUBLISH_DECISION for the alert step.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Steps that must report "success". Verdicts are left out on purpose: a failed verdict update
# keeps the last verdicts.json, which the claim guards then check like any other file.
REQUIRED_STEPS = ("run", "downstream", "licensing", "claims")
PUBLISHABLE_GATES = {"passed", "partial"}  # partial = some sections held at their last verified data


def decide(outcomes: dict[str, str | None], report: dict | None) -> tuple[bool, list[str]]:
    reasons = []
    for step in REQUIRED_STEPS:
        got = outcomes.get(step) or "missing"
        if got != "success":
            reasons.append(f"step '{step}' {got}")
    if report is None:
        reasons.append("run_report.json missing or unreadable")
    else:
        if report.get("status") not in ("ok", "degraded"):
            reasons.append(f"run status {report.get('status')!r}")
        if report.get("gate") not in PUBLISHABLE_GATES:
            reasons.append(f"publish gate {report.get('gate')!r}")
        if report.get("published") is not True:
            reasons.append("export did not run")
        critical = [n for n, r in (report.get("ingest") or {}).items()
                    if r.get("status") == "failed" and r.get("critical")]
        if critical:
            reasons.append("critical source failed: " + ", ".join(critical))
    return not reasons, reasons


def check_snapshot(path: Path) -> list[str]:
    """For site.yml: the snapshot's own run report must say it published cleanly."""
    try:
        report = json.loads(path.read_text())
    except (OSError, ValueError):
        return [f"{path} missing or unreadable"]
    _, reasons = decide({s: "success" for s in REQUIRED_STEPS}, report)
    return reasons


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--snapshot"]:
        reasons = check_snapshot(Path(argv[1]))
        print("snapshot ok" if not reasons else "snapshot NOT publishable: " + "; ".join(reasons))
        return 1 if reasons else 0
    outcomes = {s: os.environ.get(f"OUTCOME_{s.upper()}") for s in REQUIRED_STEPS}
    path = Path(os.environ.get("GMM_DATA_DIR", "data")) / "run_report.json"
    try:
        report = json.loads(path.read_text()) if path.is_file() else None
    except ValueError:
        report = None
    ok, reasons = decide(outcomes, report)
    print("publish" if ok else "HOLD: " + "; ".join(reasons))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"publish={'true' if ok else 'false'}\nreason={'; '.join(reasons)[:500]}\n")
    if os.environ.get("PUBLISH_DECISION"):
        Path(os.environ["PUBLISH_DECISION"]).write_text(json.dumps({"publish": ok, "reasons": reasons}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
