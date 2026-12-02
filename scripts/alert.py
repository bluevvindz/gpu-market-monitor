"""Turn data/run_report.json into alerts. Runs at the end of every pipeline run.

* failed/degraded -> open (or update) one GitHub issue labelled pipeline-alert.
  GitHub emails the repo owner about new issues, so this needs no secrets.
  A comment is added only when the set of problems changes, not every run.
* ok -> close the open alert issue with a "recovered" comment.
* Optional ALERT_WEBHOOK_URL (Slack or Discord incoming webhook) gets the same
  messages on state changes.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import requests

API = "https://api.github.com"
LABEL = "pipeline-alert"


def gh(method: str, path: str, **kw):
    r = requests.request(method, f"{API}{path}", timeout=30, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}, **kw)
    if r.status_code >= 400:
        print(f"GitHub API {method} {path}: {r.status_code} {r.text[:300]}", file=sys.stderr)
    return r


def describe(report: dict) -> tuple[str, str, str]:
    problems = []
    if report.get("gate") == "blocked":
        errs = report.get("dbt", {}).get("errors", [])
        problems.append("**Publish gate blocked** (dbt errors); the site keeps the last good data.")
        problems += [f"  - `{e.get('node')}`: {str(e.get('message'))[:300]}" for e in errs[:10]]
    for name, r in report.get("ingest", {}).items():
        if r.get("status") == "failed":
            problems.append(f"- Source **{name}** failed{' (critical)' if r.get('critical') else ''}: {r.get('error')}")
    for s in report.get("stale", []):
        problems.append(f"- Source **{s['source']}** is stale: last success "
                        f"{s['hours_since_success']}h ago (limit {s['stale_after_hours']}h). Last error: {s.get('last_error')}")
    ver = report.get("verification") or {}
    if ver.get("held"):
        problems.append(f"- **Held for verification:** {', '.join(ver['held'])}. These sections keep their last "
                        "verified data on the site until the failing checks pass (gmm/verify.py):")
        problems += [f"  - {d}" for d in ver.get("failed", [])[:10]]
        if ver.get("error"):
            problems.append(f"  - verifier error: {ver['error']}")
    for w in ver.get("warnings", [])[:10]:
        problems.append(f"- Check warning: {w}")
    signature = "|".join(sorted(p.split(":")[0] for p in problems))
    names = sorted(set(report.get("failed_sources", []) + [s["source"] for s in report.get("stale", [])]))
    names += [f"held: {h}" for h in ver.get("held", [])] + (["check warnings"] if ver.get("warnings") else [])
    title = f"Data pipeline {report.get('status')}: " + ", ".join(names or ["publish gate blocked"])
    return title[:200], "\n".join(problems), signature


def webhook(text: str) -> None:
    url = os.environ.get("ALERT_WEBHOOK_URL")
    if url:
        try:
            requests.post(url, json={"text": text, "content": text[:1900]}, timeout=15)
        except requests.RequestException as e:
            print(f"webhook failed: {e}", file=sys.stderr)


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    path = Path(os.environ.get("GMM_DATA_DIR", "data")) / "run_report.json"
    if not path.exists():
        report = {"status": "failed", "gate": "blocked",
                  "dbt": {"errors": [{"node": "pipeline", "message": "run crashed before writing run_report.json"}]}}
    else:
        report = json.loads(path.read_text())
    gh("POST", f"/repos/{repo}/labels", json={"name": LABEL, "color": "d73a4a"})  # 422 if it exists: fine
    open_issues = gh("GET", f"/repos/{repo}/issues", params={"labels": LABEL, "state": "open"}).json()
    open_issue = open_issues[0] if isinstance(open_issues, list) and open_issues else None

    if report.get("status") == "ok":
        if open_issue:
            gh("POST", f"/repos/{repo}/issues/{open_issue['number']}/comments",
               json={"body": f"Recovered: run {run_url} completed cleanly. Closing."})
            gh("PATCH", f"/repos/{repo}/issues/{open_issue['number']}", json={"state": "closed"})
            webhook(f"GPU Market Monitor pipeline recovered. {run_url}")
        return 0

    title, body, signature = describe(report)
    marker = f"<!-- signature:{signature} -->"
    text = f"{body}\n\nRun: {run_url}\n\n{marker}"
    if not open_issue:
        gh("POST", f"/repos/{repo}/issues", json={"title": title, "body": text, "labels": [LABEL]})
        webhook(f"{title}\n{body[:1500]}\n{run_url}")
    elif marker not in (open_issue.get("body") or ""):
        gh("PATCH", f"/repos/{repo}/issues/{open_issue['number']}", json={"title": title, "body": text})
        gh("POST", f"/repos/{repo}/issues/{open_issue['number']}/comments", json={"body": f"Problems changed:\n\n{text}"})
        webhook(f"{title} (changed)\n{body[:1500]}\n{run_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
