"""Segment / product-line / geography revenue from each filing's XBRL instance.

companyfacts drops every fact that carries a dimension, and segment revenue
(NVIDIA Data Center vs Gaming, AMD Client vs Data Center, AWS, Azure...) is
only reported dimensionally. So for each 10-Q/10-K we download the filing's
XBRL instance document and keep revenue facts that carry exactly one
explicit dimension (segment, product/service or geography axis), plus the
undimensioned total so downstream tests can reconcile segments to totals.

Incremental: processed accession numbers are remembered, and at most
`max_filings_per_run` new filings are parsed per run.
"""
from __future__ import annotations

import io
import json
import re

import pandas as pd
from lxml import etree

from gmm.core import Http, SourceError, SourceResult, data_dir, raw_dir, read_csv_config, upsert_parquet, utcnow

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE = "https://data.sec.gov/submissions/{name}"
INDEX = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/index.json"
FILE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{name}"

FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT"}
REVENUE_CONCEPTS = {
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
}
NEUTRAL_DIMS = {("srt:ConsolidationItemsAxis", "us-gaap:OperatingSegmentsMember")}
# Bump when parse_instance changes so already-processed filings are re-parsed.
PARSER_VERSION = 2
XBRLI = "http://www.xbrl.org/2003/instance"
XBRLDI = "http://xbrl.org/2006/xbrldi"
LINKBASE_RE = re.compile(r"_(cal|def|lab|pre|ref)\.xml$", re.I)

COLUMNS = ["ticker", "cik", "accn", "form", "filed", "report_date", "concept", "start_date",
           "end_date", "axis", "member", "value", "unit", "fetched_at"]


def processed_path():
    p = data_dir() / "raw_meta" / "edgar_segments_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def list_filings(http: Http, cik: int, since_year: int) -> list[dict]:
    sub = http.get(SUBMISSIONS.format(cik=cik)).json()
    blocks = [sub["filings"]["recent"]]
    for f in sub["filings"].get("files", []):
        if f.get("filingTo", "9999")[:4] >= str(since_year):
            blocks.append(http.get(SUBMISSIONS_PAGE.format(name=f["name"])).json())
    out = []
    for b in blocks:
        for i, form in enumerate(b["form"]):
            if form in FORMS and b["filingDate"][i][:4] >= str(since_year):
                out.append({"accn": b["accessionNumber"][i], "form": form,
                            "filed": b["filingDate"][i], "report_date": b["reportDate"][i]})
    return sorted(out, key=lambda r: r["filed"])


def pick_instance(index_json: dict) -> str | None:
    items = index_json.get("directory", {}).get("item", [])
    names = [(it["name"], int(it.get("size") or 0)) for it in items]
    htm = [n for n, _ in names if n.lower().endswith("_htm.xml")]
    if htm:
        return htm[0]
    cands = [(n, s) for n, s in names
             if n.lower().endswith(".xml") and not LINKBASE_RE.search(n)
             and n not in ("FilingSummary.xml",)]
    return max(cands, key=lambda t: t[1])[0] if cands else None


def parse_instance(xml_bytes: bytes) -> list[dict]:
    """Return revenue facts with 0 or 1 explicit dimensions."""
    root = etree.parse(io.BytesIO(xml_bytes), etree.XMLParser(huge_tree=True, recover=True)).getroot()
    nsmap = {k or "": v for k, v in root.nsmap.items()}

    def qname(text: str) -> str:
        # normalize prefixes so "us-gaap:Foo" is stable across filings
        if ":" not in text:
            return text
        pfx, local = text.split(":", 1)
        uri = nsmap.get(pfx, "")
        if "fasb.org/us-gaap" in uri:
            pfx = "us-gaap"
        elif "fasb.org/srt" in uri:
            pfx = "srt"
        return f"{pfx}:{local}"

    contexts: dict[str, dict] = {}
    for ctx in root.iter(f"{{{XBRLI}}}context"):
        period = ctx.find(f"{{{XBRLI}}}period")
        if period is None:
            continue
        start = period.findtext(f"{{{XBRLI}}}startDate")
        end = period.findtext(f"{{{XBRLI}}}endDate")
        if not (start and end):
            continue  # revenue is a duration concept
        dims = [(qname(m.get("dimension", "")), qname((m.text or "").strip()))
                for m in ctx.iter(f"{{{XBRLDI}}}explicitMember")]
        # Since ASU 2023-07 (filings from ~2024) segment facts also carry
        # ConsolidationItemsAxis=OperatingSegmentsMember. That second member
        # adds no information, so drop it and keep the segment dimension.
        if len(dims) == 2:
            dims = [d for d in dims if d not in NEUTRAL_DIMS] or dims
        typed = list(ctx.iter(f"{{{XBRLDI}}}typedMember"))
        if len(dims) > 1 or typed:
            continue
        contexts[ctx.get("id")] = {"start": start.strip(), "end": end.strip(),
                                   "axis": dims[0][0] if dims else None,
                                   "member": dims[0][1] if dims else None}
    units: dict[str, str] = {}
    for u in root.iter(f"{{{XBRLI}}}unit"):
        measures = [m.text.strip() for m in u.iter(f"{{{XBRLI}}}measure") if m.text]
        if len(measures) == 1:  # simple monetary unit; ratios/per-share have divide
            units[u.get("id")] = measures[0].split(":")[-1].upper()
    facts = []
    seen = set()
    for el in root.iter():
        if not isinstance(el.tag, str) or not el.tag.startswith("{"):
            continue
        uri, local = el.tag[1:].split("}", 1)
        if local not in REVENUE_CONCEPTS or "fasb.org/us-gaap" not in uri:
            continue
        ctx = contexts.get(el.get("contextRef"))
        if ctx is None or el.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true":
            continue
        try:
            val = float((el.text or "").strip())
        except ValueError:
            continue
        key = (local, ctx["start"], ctx["end"], ctx["axis"], ctx["member"])
        if key in seen:
            continue
        seen.add(key)
        facts.append({"concept": local, "start_date": ctx["start"], "end_date": ctx["end"],
                      "axis": ctx["axis"], "member": ctx["member"], "value": val,
                      "unit": units.get(el.get("unitRef"), el.get("unitRef"))})
    return facts


def run(cfg: dict, http: Http) -> SourceResult:
    since = int(cfg.get("since_year", 2016))
    cap = int(cfg.get("max_filings_per_run", 60))
    pp = processed_path()
    processed: dict[str, str] = json.loads(pp.read_text()) if pp.exists() else {}
    if processed.get("_parser_version") != str(PARSER_VERSION):
        processed = {"_parser_version": str(PARSER_VERSION)}
    fetched_at = utcnow().isoformat()
    new_rows, parsed, backlog, skipped, errors = [], 0, 0, [], []
    out = raw_dir("edgar_segments")

    todo = []
    for c in read_csv_config("companies.csv"):
        for f in list_filings(http, int(c["cik"]), since):
            if f["accn"] not in processed:
                todo.append((c, f))
    todo.sort(key=lambda t: t[1]["filed"], reverse=True)  # newest first so live data lands first
    backlog = max(0, len(todo) - cap)

    by_ticker: dict[str, list[dict]] = {}
    for c, f in todo[:cap]:
        cik = int(c["cik"])
        accn_nd = f["accn"].replace("-", "")
        try:
            idx = http.get(INDEX.format(cik=cik, accn=accn_nd)).json()
            name = pick_instance(idx)
            if not name:
                processed[f["accn"]] = "no_instance"
                skipped.append(f["accn"])
                continue
            xml = http.get(FILE.format(cik=cik, accn=accn_nd, name=name), timeout=120).content
            facts = parse_instance(xml)
        except Exception as e:  # one bad filing must not sink the batch
            errors.append(f"{f['accn']}: {e}")
            continue
        for fa in facts:
            fa.update({"ticker": c["ticker"], "cik": cik, "accn": f["accn"], "form": f["form"],
                       "filed": f["filed"], "report_date": f["report_date"], "fetched_at": fetched_at})
        by_ticker.setdefault(c["ticker"], []).extend(facts)
        processed[f["accn"]] = f"ok:{len(facts)}"
        parsed += 1

    for ticker, rows in by_ticker.items():
        if not rows:
            continue
        df = pd.DataFrame(rows, columns=COLUMNS)
        for col in ("filed", "report_date", "start_date", "end_date"):
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
        upsert_parquet(df, out / f"{ticker}.parquet",
                       keys=["accn", "concept", "start_date", "end_date", "axis", "member"])
        new_rows.extend(rows)

    pp.write_text(json.dumps(processed, indent=1, sort_keys=True))
    attempted = min(cap, len(todo))
    if attempted and len(errors) > attempted / 2:
        raise SourceError(f"{len(errors)}/{attempted} filings failed; first: {errors[0]}")
    last = max((r["end_date"] for r in new_rows), default=None)
    return SourceResult(rows=len(new_rows),
                        detail={"filings_parsed": parsed, "backlog": backlog, "no_instance": skipped, "errors": errors[:10]},
                        last_data_date=str(last) if last else None)
