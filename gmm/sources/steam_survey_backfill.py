"""Backfill Steam survey history from the Internet Archive.

Uses the Wayback CDX API to list one capture per month for each survey page,
then fetches the raw capture (`id_` mode, no Wayback toolbar) and parses it
with the same parser as the live scraper. Resumable: at most
`max_snapshots_per_run` captures per run; done months are skipped.
Captures whose layout can't be parsed (very old page designs) are recorded
as skipped instead of failing the run.
"""
from __future__ import annotations

import datetime as dt
import json

from gmm.core import Http, SourceError, SourceResult, data_dir, utcnow
from gmm.sources.steam_survey import PAGES, store_snapshot

CDX = ("https://web.archive.org/cdx/search/cdx?url={url}&output=json&fl=timestamp,statuscode"
       "&filter=statuscode:200&collapse=timestamp:6&from={since}")
RAW = "https://web.archive.org/web/{ts}id_/{url}"
# Bump when the parser learns new layouts so previously skipped captures are retried.
PARSER_VERSION = 2


def _progress_path():
    p = data_dir() / "raw_meta" / "steam_backfill.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def run(cfg: dict, http: Http) -> SourceResult:
    since = cfg.get("since", "2012-01").replace("-", "")
    cap = int(cfg.get("max_snapshots_per_run", 30))
    pp = _progress_path()
    prog = json.loads(pp.read_text()) if pp.exists() else {"done": {}, "skipped": {}}
    if prog.get("parser_version") != PARSER_VERSION:
        prog["skipped"], prog["parser_version"] = {}, PARSER_VERSION
    todo = []
    for page, url in PAGES.items():
        r = http.get(CDX.format(url=url, since=since), timeout=90)
        rows = r.json()[1:] if r.text.strip() else []
        for ts, _status in rows:
            key = f"{page}:{ts[:6]}"
            if key not in prog["done"] and key not in prog["skipped"]:
                todo.append((page, url, ts, key))
    todo.sort(key=lambda t: t[2], reverse=True)  # newest first: most useful history lands first
    added, parsed, failed = 0, 0, []
    for page, url, ts, key in todo[:cap]:
        try:
            r = http.get(RAW.format(ts=ts, url=url), timeout=90, retries=2)
            snap = dt.datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=dt.UTC)
            added += store_snapshot(page, r.text, snap, "wayback")
            prog["done"][key] = ts
            parsed += 1
        except SourceError as e:
            prog["skipped"][key] = f"{ts}: {str(e)[:120]}"
            failed.append(key)
    prog["updated_at"] = utcnow().isoformat()
    pp.write_text(json.dumps(prog, indent=1, sort_keys=True))
    remaining = max(0, len(todo) - cap)
    return SourceResult(rows=added, detail={"snapshots_parsed": parsed, "skipped": failed,
                                            "remaining": remaining,
                                            "months_done": len(prog["done"])})
