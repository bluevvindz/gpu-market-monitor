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
from gmm.sources.release_headlines import parse_headline

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE = "https://data.sec.gov/submissions/{name}"
INDEX_HTM = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{accn}-index.htm"
FILE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{name}"
MAX_CHARS = 60_000
PARSER_VERSION = 4  # bump when release_headlines changes: stored texts are re-parsed, not re-fetched
HEADLINE_COLS = ["revenue_usd", "period_end", "guide_low_usd", "guide_high_usd", "parse_note"]


def add_headlines(df: pd.DataFrame) -> pd.DataFrame:
    fye = {c["ticker"]: int(c["fiscal_year_end_month"]) for c in read_csv_config("companies.csv")}
    parsed = [parse_headline(t or "", pd.Timestamp(f).date(), fye.get(tk, 12))
              for t, f, tk in zip(df["text"], df["filed"], df["ticker"], strict=True)]
    for col in HEADLINE_COLS:
        df[col] = [p[col] for p in parsed]
    df["parser_version"] = PARSER_VERSION
    return df  # a release is ~10-40k chars of text; tables flatten badly past that


def processed_path():
    p = data_dir() / "raw_meta" / "earnings_releases_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def find_ex991(index_html: bytes) -> str | None:
    """File name of the EX-99.1 document from a filing's -index.htm table."""
    doc = lhtml.fromstring(index_html)
    found = {}
    for tr in doc.iter("tr"):
        cells = [c.text_content().strip() for c in tr.findall("td")]
        a = tr.find(".//a")
        if len(cells) >= 4 and a is not None and a.get("href"):
            found.setdefault(cells[3].upper(), a.get("href").rsplit("/", 1)[-1])
    for typ, name in found.items():
        if re.fullmatch(r"EX-99\.?0?1", typ):
            return name
    return found.get("EX-99")  # some older filings number the release plain EX-99


def release_filings(http: Http, cik: int, since: str) -> list[dict]:
    """8-K Item 2.02 filings since `since`, from the recent list and the older submissions pages."""
    sub = http.get(SUBMISSIONS.format(cik=cik)).json()
    pages = [sub["filings"]["recent"]]
    for f in sub["filings"].get("files", []):
        if f.get("filingTo", "9999") >= since:
            pages.append(http.get(SUBMISSIONS_PAGE.format(name=f["name"])).json())
    out = []
    for r in pages:
        items = r.get("items") or [""] * len(r["form"])
        for i, form in enumerate(r["form"]):
            if form == "8-K" and "2.02" in (items[i] or "") and r["filingDate"][i] >= since:
                out.append({"cik": cik, "accn": r["accessionNumber"][i], "filed": r["filingDate"][i],
                            "report_date": r["reportDate"][i]})
    return out


def fetch_release(http: Http, f: dict) -> tuple[str | None, str | None]:
    """(url, text) of the filing's EX-99.1, or (None, None) when it has none."""
    accn_nd = f["accn"].replace("-", "")
    name = find_ex991(http.get(INDEX_HTM.format(cik=f["cik"], accn_nd=accn_nd, accn=f["accn"])).content)
    if not name:
        return None, None
    url = FILE.format(cik=f["cik"], accn_nd=accn_nd, name=name)
    return url, clean_text(http.get(url, timeout=60).content)


def clean_text(raw: bytes) -> str:
    if not raw.lstrip()[:1] == b"<":  # pre-2010s exhibits are sometimes plain .txt
        text = raw.decode("utf-8", "replace")
        text = re.sub(r"[ \t\xa0]+", " ", text)
        return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:MAX_CHARS]
    doc = lhtml.fromstring(raw)
    for bad in doc.xpath("//script|//style"):
        bad.drop_tree()
    text = doc.text_content()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:MAX_CHARS]


def reparse_stored() -> int:
    """Re-parse stored releases when the headline parser changed (no re-download). Called on every
    pipeline run, not only when the source is due, so a parser fix shows up on the next run.
    Returns the number of releases re-parsed."""
    store = raw_dir("earnings_releases") / "earnings_releases.parquet"
    if not store.exists():
        return 0
    old = pd.read_parquet(store)
    if "parser_version" in old and (old["parser_version"] == PARSER_VERSION).all():
        return 0
    add_headlines(old).to_parquet(store, index=False)
    return len(old)


def run(cfg: dict, http: Http) -> SourceResult:
    since = str(cfg.get("since", "2023-01-01"))
    cap = int(cfg.get("max_filings_per_run", 40))
    pp = processed_path()
    processed = json.loads(pp.read_text()) if pp.exists() else {}
    reparse_stored()
    todo = []
    for c in read_csv_config("companies.csv"):
        todo += [{**f, "ticker": c["ticker"]} for f in release_filings(http, int(c["cik"]), since)
                 if f["accn"] not in processed]
    todo.sort(key=lambda f: f["filed"], reverse=True)
    rows, errors = [], []
    fetched_at = utcnow().isoformat()
    for f in todo[:cap]:
        try:
            url, text = fetch_release(http, f)
        except Exception as e:
            errors.append(f"{f['accn']}: {e}")
            continue
        if not url:
            processed[f["accn"]] = "no_ex99_1"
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
        df = add_headlines(df)
        upsert_parquet(df, raw_dir("earnings_releases") / "earnings_releases.parquet", keys=["accn"])
    return SourceResult(rows=len(rows), last_data_date=max((r["filed"] for r in rows), default=None),
                        detail={"backlog": max(0, len(todo) - cap), "errors": errors[:5]})
