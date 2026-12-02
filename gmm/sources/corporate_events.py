"""Dated corporate events: every Form 8-K the tracked companies file, by item code.

The item code and the filing date are the fact (e.g. Item 5.02 = departure or
appointment of officers, filed 2026-11-12). Nothing is parsed from the body and
no names are kept, so the site can cite "NVIDIA filed an 8-K under Item 5.02 on
Nov 12" with the SEC link, never a news paraphrase.
"""
from __future__ import annotations

import pandas as pd

from gmm.core import Http, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{doc}"
FORMS = {"8-K", "8-K/A", "6-K"}  # 6-K: foreign issuers (none tracked yet; no item codes)


def run(cfg: dict, http: Http) -> SourceResult:
    since = str(cfg.get("since", "2019-01-01"))
    fetched_at = utcnow().isoformat()
    rows = []
    for c in read_csv_config("companies.csv"):
        cik = int(c["cik"])
        r = http.get(SUBMISSIONS.format(cik=cik)).json()["filings"]["recent"]
        n = len(r["form"])
        items = r.get("items") or [""] * n
        for i in range(n):
            if r["form"][i] not in FORMS or r["filingDate"][i] < since:
                continue
            accn = r["accessionNumber"][i]
            rows.append({"ticker": c["ticker"], "cik": cik, "accn": accn, "form": r["form"][i],
                         "filed": r["filingDate"][i], "report_date": r["reportDate"][i] or None,
                         "items": items[i] or "",
                         "url": DOC.format(cik=cik, accn_nd=accn.replace("-", ""), doc=r["primaryDocument"][i]),
                         "fetched_at": fetched_at})
    df = pd.DataFrame(rows, columns=["ticker", "cik", "accn", "form", "filed", "report_date", "items", "url",
                                     "fetched_at"])
    for col in ("filed", "report_date"):
        df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
    if not df.empty:
        upsert_parquet(df, raw_dir("corporate_events") / "corporate_events.parquet", keys=["accn"])
    return SourceResult(rows=len(df), last_data_date=str(max(df["filed"])) if len(df) else None,
                        detail={"by_ticker": df.groupby("ticker").size().to_dict() if len(df) else {}})
