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
import re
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
    incomplete = report.get("completeness") or []
    if incomplete:
        problems.append("**Publish gate blocked: raw data shrank.** Nothing was published; the site and the public "
                        "data keep their last good versions (gmm/completeness.py). If the shrink is intended, set "
                        "GMM_ACCEPT_DROPS=<table> for one run:")
        problems += [f"  - {p['detail']}" for p in incomplete[:15]]
    elif report.get("blocked_by", {}).get("critical_sources"):
        problems.append("**Publish gate blocked: a critical source failed** ("
                        + ", ".join(report["blocked_by"]["critical_sources"])
                        + "). Nothing was published; the site and the public data keep their last good versions.")
    elif report.get("gate") == "blocked":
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
    claims = report.get("claims") or {}
    if claims.get("failed"):
        problems.append("- **Claim guards failed: nothing was published.** The site and the data branch keep their last "
                        "good versions until the wording is updated or the data supports it again (site/src/lib/claims.js):")
        problems += [f"  - `{c['id']}` ({c['page']}): \"{c['quote']}\". {c.get('detail', '')}" for c in claims["failed"][:15]]
    if report.get("held_reasons"):
        problems.append("- **Not published.** The data branch and the site keep their last good versions: "
                        + "; ".join(report["held_reasons"]))
    for w in ver.get("warnings", [])[:10]:
        problems.append(f"- Check warning: {w}")
    signature = "|".join(sorted(p.split(":")[0] for p in problems))
    names = sorted(set(report.get("failed_sources", []) + [s["source"] for s in report.get("stale", [])]))
    names += [f"held: {h}" for h in ver.get("held", [])] + (["check warnings"] if ver.get("warnings") else [])
    names += [f"claim: {c['id']}" for c in claims.get("failed", [])]
    names += [f"incomplete: {p['table']}" for p in incomplete]
    names += ["not published"] if report.get("held_reasons") else []
    title = f"Data pipeline {report.get('status')}: " + ", ".join(names or ["publish gate blocked"])
    return title[:200], "\n".join(problems), signature


def webhook(text: str) -> None:
    url = os.environ.get("ALERT_WEBHOOK_URL")
    if url:
        try:
            requests.post(url, json={"text": text, "content": text[:1900]}, timeout=15)
        except requests.RequestException as e:
            print(f"webhook failed: {e}", file=sys.stderr)


GAP_LABEL = "catalog-gap"


def catalog_gap_issue(repo: str, report: dict, run_url: str) -> None:
    """One issue listing GPUs to add to gpu_catalog.csv; closed when the list is empty."""
    gaps = report.get("catalog_gaps")
    if gaps is None:  # gate blocked: no fresh information
        return
    lines = [f"- **{g['gpu_model']}** ({g['vendor']}): first seen in Steam {str(g['first_seen'])[:7]}, "
             f"{g['latest_share_pct']}% of users" for g in gaps.get("steam_models_missing", [])]
    lines += [f"- **{v}**: in the catalog, but Keepa search found no matching Amazon listing "
              f"(pin one in keepa_asins.csv?)" for v in gaps.get("variants_without_listings", [])]
    gh("POST", f"/repos/{repo}/labels", json={"name": GAP_LABEL, "color": "fbca04"})
    found = gh("GET", f"/repos/{repo}/issues", params={"labels": GAP_LABEL, "state": "open"}).json()
    issue = found[0] if isinstance(found, list) and found else None
    if not lines:
        if issue:
            gh("POST", f"/repos/{repo}/issues/{issue['number']}/comments", json={"body": "All covered. Closing."})
            gh("PATCH", f"/repos/{repo}/issues/{issue['number']}", json={"state": "closed"})
        return
    body = ("New or untracked GPUs. Add each to `transform/seeds/gpu_catalog.csv` with its US launch MSRP "
            "and the URL that states it; Keepa listings are found automatically on the next run.\n\n"
            + "\n".join(lines) + f"\n\nRun: {run_url}")
    sig = f"<!-- gaps:{'|'.join(sorted(lines))} -->"
    if not issue:
        gh("POST", f"/repos/{repo}/issues", json={"title": "GPU catalog needs updating", "body": body + sig,
                                                   "labels": [GAP_LABEL]})
        webhook("GPU catalog needs updating:\n" + "\n".join(lines)[:1500])
    elif sig not in (issue.get("body") or ""):
        gh("PATCH", f"/repos/{repo}/issues/{issue['number']}", json={"body": body + sig})


VERDICT_LABEL = "verdict-log"


def verdict_issue(repo: str, run_url: str) -> None:
    """One standing issue that logs the site's conclusions changing (site/src/lib/verdicts.js).

    A change of reading, or a verdict that no approved wording fits, adds a comment (GitHub emails the
    owner). These never block publishing: the page switches wording or shows the numbers alone."""
    path = Path(os.environ.get("VERDICTS_REPORT", ""))
    if not os.environ.get("VERDICTS_REPORT") or not path.is_file():
        return
    rep = json.loads(path.read_text())
    changes, none = rep.get("changes") or [], rep.get("none") or []
    gh("POST", f"/repos/{repo}/labels", json={"name": VERDICT_LABEL, "color": "0e8a16"})
    found = gh("GET", f"/repos/{repo}/issues", params={"labels": VERDICT_LABEL, "state": "open"}).json()
    issue = found[0] if isinstance(found, list) and found else None
    sig = f"<!-- none:{'|'.join(sorted(n['id'] for n in none))} -->"
    if not issue:
        if not changes and not none:
            return
        issue = gh("POST", f"/repos/{repo}/issues", json={
            "title": "Site conclusions: changes and gaps",
            "body": ("A log of the site's headline conclusions changing with the data (site/src/lib/verdicts.js). "
                     "Nothing here blocks publishing. Each change went live only after the new reading held on a "
                     "later month or quarter of data or for 14 days, and the page says when it changed. A verdict that no "
                     "approved wording fits shows its numbers without a conclusion until a wording is added.\n\n<!-- none: -->"),
            "labels": [VERDICT_LABEL]}).json()
    lines = [f"- **{c['what']}** changed from \"{c['from']}\" to \"{c['to']}\". " + (f"Evidence: {c['detail']}" if c.get('detail') else "") for c in changes]
    if sig not in (issue.get("body") or ""):
        lines += [f"- **{n['what']}**: no approved wording fits, so the page shows the numbers only." + (f" Evidence: {n['detail']}" if n.get('detail') else "") for n in none]
        if not none:
            lines.append("- Every verdict has a fitting wording again.")
        body = re.sub(r"<!-- none:.*? -->", "", issue.get("body") or "") + sig
        gh("PATCH", f"/repos/{repo}/issues/{issue['number']}", json={"body": body})
    if lines:
        gh("POST", f"/repos/{repo}/issues/{issue['number']}/comments", json={"body": "\n".join(lines) + f"\n\nRun: {run_url}"})
        webhook("GPU Market Monitor conclusions:\n" + "\n".join(lines)[:1500])


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    path = Path(os.environ.get("GMM_DATA_DIR", "data")) / "run_report.json"
    if not path.exists():
        report = {"status": "failed", "gate": "blocked",
                  "dbt": {"errors": [{"node": "pipeline", "message": "run crashed before writing run_report.json"}]}}
    else:
        report = json.loads(path.read_text())
    # Claim guards run after the pipeline wrote its report; a failed guard means nothing was published.
    claims_path = Path(os.environ.get("CLAIMS_REPORT", ""))
    if os.environ.get("CLAIMS_REPORT") and claims_path.is_file():
        claims = json.loads(claims_path.read_text())
        if claims.get("failed"):
            report["claims"] = claims
            report["status"] = "failed"
    # The publish decision (scripts/publish_gate.py) can hold a run whose own report looks fine,
    # e.g. analytics crashed or a required step was skipped. Say so.
    dec_path = Path(os.environ.get("PUBLISH_DECISION", ""))
    if os.environ.get("PUBLISH_DECISION") and dec_path.is_file():
        dec = json.loads(dec_path.read_text())
        if not dec.get("publish"):
            report["held_reasons"] = dec.get("reasons", [])
            report["status"] = "failed"
    catalog_gap_issue(repo, report, run_url)
    # Only when this run's state reached the data branch: otherwise the next run logs the same change again.
    marker = os.environ.get("PUBLISHED_MARKER")
    if marker and Path(marker).is_file():
        try:
            verdict_issue(repo, run_url)
        except Exception as e:  # never let the log stop the failure alert below
            print(f"verdict log failed: {e}", file=sys.stderr)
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
