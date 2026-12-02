"""TSMC monthly revenue from the Form 6-K it furnishes to the SEC each month.

TSMC's own website terms forbid republishing, but the same report is filed
with the SEC around the 10th of each month, and SEC filings may be
redistributed with a citation. Each report gives the month's net revenue (NT$
million) plus the prior month and the same month a year earlier, so one report
also back-checks earlier ones.

Only 6-Ks filed on days 1-15 are opened (monthly revenue reports always are);
a filing that isn't a revenue report is remembered and never fetched again.
"""
from __future__ import annotations

import calendar
import json
import re

import pandas as pd
from lxml import html as lhtml

from gmm.core import Http, SourceError, SourceResult, data_dir, raw_dir, upsert_parquet, utcnow

CIK = 1046179
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE = "https://data.sec.gov/submissions/{name}"
DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{doc}"
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}

SENTENCE = re.compile(r"revenues?\s+for\s+([A-Z][a-z]+)\s+(\d{4})\s+(?:was|were)\s+approximately\s+NT\$\s?([\d,.]+)\s+billion",
                      re.I)
# Press-release table row: Net Revenue(s) | this month | prior month | MoM% | year-ago month | ...
TABLE_ROW = re.compile(r"Net\s+Revenues?\s+([\d,]{5,})\s+([\d,]{5,})\s+\(?\s*-?[\d.]+\s*\)?\s+([\d,]{5,})", re.I)


def processed_path():
    p = data_dir() / "raw_meta" / "tsmc_revenue_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def parse_report(text: str) -> list[dict]:
    """Rows of (month, revenue_ntd_m, basis) from one 6-K's text."""
    text = re.sub(r"\s+", " ", text)
    m = SENTENCE.search(text)
    if not m or m.group(1).lower() not in MONTHS:
        return []
    month = pd.Timestamp(year=int(m.group(2)), month=MONTHS[m.group(1).lower()], day=1)
    t = TABLE_ROW.search(text)
    if t:
        cur, prev, yago = (float(x.replace(",", "")) for x in t.groups())
        return [{"month": month.date(), "revenue_ntd_m": cur, "basis": "reported"},
                {"month": (month - pd.DateOffset(months=1)).date(), "revenue_ntd_m": prev, "basis": "comparative"},
                {"month": (month - pd.DateOffset(years=1)).date(), "revenue_ntd_m": yago, "basis": "comparative"}]
    return [{"month": month.date(), "revenue_ntd_m": float(m.group(3).replace(",", "")) * 1000,
             "basis": "reported_rounded"}]


def list_6k(http: Http, since_year: int) -> list[dict]:
    sub = http.get(SUBMISSIONS.format(cik=CIK)).json()
    blocks = [sub["filings"]["recent"]]
    for f in sub["filings"].get("files", []):
        if f.get("filingTo", "9999")[:4] >= str(since_year):
            blocks.append(http.get(SUBMISSIONS_PAGE.format(name=f["name"])).json())
    out = []
    for b in blocks:
        for i, form in enumerate(b["form"]):
            filed = b["filingDate"][i]
            if form == "6-K" and filed[:4] >= str(since_year) and int(filed[8:10]) <= 15:
                out.append({"accn": b["accessionNumber"][i], "filed": filed, "doc": b["primaryDocument"][i]})
    return sorted(out, key=lambda r: r["filed"], reverse=True)


def run(cfg: dict, http: Http) -> SourceResult:
    since = int(cfg.get("since_year", 2015))
    cap = int(cfg.get("max_filings_per_run", 80))
    pp = processed_path()
    processed = json.loads(pp.read_text()) if pp.exists() else {}
    todo = [f for f in list_6k(http, since) if f["accn"] not in processed]
    # Newest first, and revenue reports (current naming) ahead of other 6-Ks.
    todo.sort(key=lambda f: f["filed"], reverse=True)
    todo.sort(key=lambda f: "revenue" not in f["doc"].lower())
    rows, errors = [], []
    fetched_at = utcnow().isoformat()
    for f in todo[:cap]:
        try:
            raw = http.get(DOC.format(cik=CIK, accn=f["accn"].replace("-", ""), doc=f["doc"]), timeout=60).content
            text = lhtml.fromstring(raw).text_content()
        except Exception as e:
            errors.append(f"{f['accn']}: {e}")
            continue
        found = parse_report(text)
        processed[f["accn"]] = f"ok:{len(found)}" if found else "not_revenue"
        for r in found:
            r.update({"accn": f["accn"], "filed": f["filed"], "fetched_at": fetched_at})
        rows += found
    pp.write_text(json.dumps(processed, indent=0, sort_keys=True))
    if rows:
        df = pd.DataFrame(rows)
        df["filed"] = pd.to_datetime(df["filed"]).dt.date
        upsert_parquet(df, raw_dir("tsmc_revenue") / "tsmc_revenue.parquet", keys=["month", "accn"])
    if errors and not rows:
        raise SourceError(f"tsmc_revenue: all fetches failed: {errors[:3]}")
    reported = [r["month"] for r in rows if r["basis"].startswith("reported")]
    return SourceResult(rows=len(rows), last_data_date=str(max(reported)) if reported else None,
                        detail={"opened": min(cap, len(todo)), "backlog": max(0, len(todo) - cap),
                                "reports": len(reported), "errors": errors[:5]})
