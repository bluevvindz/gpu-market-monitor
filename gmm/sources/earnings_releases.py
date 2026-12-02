"""Earnings press releases (8-K Item 2.02, Exhibit 99.1) for the tracked companies.

These give the AI briefing quotable, citable context that XBRL doesn't carry:
guidance, management's own segment commentary, capex outlooks. SEC material
may be redistributed with a citation. We keep plain text plus the source URL.
"""
from __future__ import annotations

import json
import re

import pandas as pd
from lxml import html as lhtml

from gmm.core import Http, SourceResult, data_dir, raw_dir, read_csv_config, upsert_parquet, utcnow

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
INDEX_HTM = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{accn}-index.htm"
FILE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{name}"
MAX_CHARS = 60_000  # a release is ~10-40k chars of text; tables flatten badly past that


def processed_path():
    p = data_dir() / "raw_meta" / "earnings_releases_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def find_ex991(index_html: bytes) -> str | None:
    """File name of the EX-99.1 document from a filing's -index.htm table."""
    doc = lhtml.fromstring(index_html)
    for tr in doc.iter("tr"):
        cells = [c.text_content().strip() for c in tr.findall("td")]
        if len(cells) >= 4 and re.fullmatch(r"EX-99\.?0?1", cells[3], re.I):
            a = tr.find(".//a")
            if a is not None and a.get("href"):
                return a.get("href").rsplit("/", 1)[-1]
    return None


def clean_text(raw: bytes) -> str:
    doc = lhtml.fromstring(raw)
    for bad in doc.xpath("//script|//style"):
        bad.drop_tree()
    text = doc.text_content()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:MAX_CHARS]


def run(cfg: dict, http: Http) -> SourceResult:
    since = str(cfg.get("since", "2023-01-01"))
    cap = int(cfg.get("max_filings_per_run", 40))
    pp = processed_path()
    processed = json.loads(pp.read_text()) if pp.exists() else {}
    todo = []
    for c in read_csv_config("companies.csv"):
        r = http.get(SUBMISSIONS.format(cik=int(c["cik"]))).json()["filings"]["recent"]
        for i, form in enumerate(r["form"]):
            if form == "8-K" and "2.02" in (r.get("items", [""] * len(r["form"]))[i] or "") \
                    and r["filingDate"][i] >= since and r["accessionNumber"][i] not in processed:
                todo.append({"ticker": c["ticker"], "cik": int(c["cik"]), "accn": r["accessionNumber"][i],
                             "filed": r["filingDate"][i], "report_date": r["reportDate"][i]})
    todo.sort(key=lambda f: f["filed"], reverse=True)
    rows, errors = [], []
    fetched_at = utcnow().isoformat()
    for f in todo[:cap]:
        accn_nd = f["accn"].replace("-", "")
        try:
            name = find_ex991(http.get(INDEX_HTM.format(cik=f["cik"], accn_nd=accn_nd, accn=f["accn"])).content)
            if not name:
                processed[f["accn"]] = "no_ex99_1"
                continue
            url = FILE.format(cik=f["cik"], accn_nd=accn_nd, name=name)
            text = clean_text(http.get(url, timeout=60).content)
        except Exception as e:
            errors.append(f"{f['accn']}: {e}")
            continue
        title = next((ln.strip() for ln in text.splitlines() if len(ln.strip()) > 25), "")[:300]
        rows.append({**{k: f[k] for k in ("ticker", "accn", "filed", "report_date")},
                     "url": url, "title": title, "text": text, "chars": len(text), "fetched_at": fetched_at})
        processed[f["accn"]] = "ok"
    pp.write_text(json.dumps(processed, indent=0, sort_keys=True))
    if rows:
        df = pd.DataFrame(rows)
        for col in ("filed", "report_date"):
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
        upsert_parquet(df, raw_dir("earnings_releases") / "earnings_releases.parquet", keys=["accn"])
    return SourceResult(rows=len(rows), last_data_date=max((r["filed"] for r in rows), default=None),
                        detail={"backlog": max(0, len(todo) - cap), "errors": errors[:5]})
