"""NVIDIA's major customers: each direct customer at 10% or more of revenue, as tagged in its filings.

NVIDIA does not name these customers and reuses letters ("Customer A") every period, so what is
comparable across periods is how many customers clear 10% and what share they add up to. The
filings tag each one in XBRL (us-gaap:ConcentrationRiskPercentage1 with srt:MajorCustomersAxis,
benchmark = revenue), which is sturdier than parsing NVIDIA's wording, which changes every year.

For each 10-Q/10-K we also record the filing's own period (the quarter, or for a 10-K the fiscal
year). If the filing tags no customer for its own period, that period gets one row with no customer,
meaning "no direct customer at 10% or more", as NVIDIA's text states in those years. A filing whose only
customer fact for its own period is one we can't use (a combined or category member) gets no row, so
a later filing's comparative fills that period instead.

Kept out: customer categories (e.g. "cloud service providers", which is a group, not a customer),
members that combine two customers into one figure, receivables concentration, geography splits,
and periods other than a quarter or a fiscal year (year-to-date halves and nine-month periods).
"""
from __future__ import annotations

import io
import json
import re

import pandas as pd
from lxml import etree

from gmm.core import Http, SourceResult, data_dir, raw_dir, upsert_parquet, utcnow
from gmm.sources.edgar_segments import FILE, INDEX, list_filings, pick_instance

CIK = 1045810
PARSER_VERSION = 1
XBRLI = "http://www.xbrl.org/2003/instance"
XBRLDI = "http://xbrl.org/2006/xbrldi"
REVENUE_BENCHMARKS = ("SalesRevenueNetMember", "RevenueFromContractWithCustomerMember", "RevenueBenchmarkMember")
# Groups of customers, not one customer. Matched against the member's local name.
CATEGORY_MEMBERS = re.compile(r"(CloudServiceProvider|ServiceProviders?|Hyperscaler|EndCustomers?|Indirect)", re.I)
COMBINED_MEMBERS = re.compile(r"\w+and(Customer|One|Two)", re.I)
# Facts a later NVIDIA filing contradicts, checked against the filing text. (accession, member) -> why.
KNOWN_MISTAGS = {
    ("0001045810-23-000227", "CustomerCMember"):
        "This 10% belongs to Q3 FY2023 (a prior-year comparative) but is tagged with Q3 FY2024's dates. "
        "For Q3 FY2024 the 10-Q text, and NVIDIA's next 10-Q, list only Customer A at 12%.",
}
COLUMNS = ["accn", "form", "filed", "report_date", "period_start", "period_end", "period_kind", "own_period",
           "member", "share_pct", "segment", "url", "parser_version", "fetched_at"]


def _kind(start: str, end: str) -> str | None:
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    if 80 <= days <= 100:
        return "quarter"
    if 350 <= days <= 375:
        return "year"
    return None


def parse_instance(xml_bytes: bytes, report_date: str, form: str) -> list[dict]:
    """Customer-concentration facts for revenue, quarter and fiscal-year periods only.

    Also returns one row with member None for the filing's own period when nothing is tagged for it."""
    root = etree.parse(io.BytesIO(xml_bytes), etree.XMLParser(huge_tree=True, recover=True)).getroot()
    ctx = {}
    for c in root.iter(f"{{{XBRLI}}}context"):
        per = c.find(f"{{{XBRLI}}}period")
        s, e = per.findtext(f"{{{XBRLI}}}startDate"), per.findtext(f"{{{XBRLI}}}endDate")
        if not (s and e):
            continue
        dims = {m.get("dimension", "").split(":")[-1]: (m.text or "").strip().split(":")[-1]
                for m in c.iter(f"{{{XBRLDI}}}explicitMember")}
        ctx[c.get("id")] = (s.strip(), e.strip(), dims, bool(list(c.iter(f"{{{XBRLDI}}}typedMember"))))
    rows, seen, skipped = [], set(), set()
    for el in root.iter():
        if not isinstance(el.tag, str) or not el.tag.endswith("}ConcentrationRiskPercentage1"):
            continue
        c = ctx.get(el.get("contextRef"))
        if c is None:
            continue
        s, e, dims, typed = c
        member = dims.get("MajorCustomersAxis")
        if (typed or not member or dims.get("ConcentrationRiskByBenchmarkAxis") not in REVENUE_BENCHMARKS
                or dims.get("ConcentrationRiskByTypeAxis") != "CustomerConcentrationRiskMember"
                or set(dims) - {"MajorCustomersAxis", "ConcentrationRiskByBenchmarkAxis", "ConcentrationRiskByTypeAxis", "StatementBusinessSegmentsAxis"}
                or CATEGORY_MEMBERS.search(member) or COMBINED_MEMBERS.search(member)):
            if member and not typed and dims.get("ConcentrationRiskByBenchmarkAxis") in REVENUE_BENCHMARKS:
                skipped.add((s, e))  # a revenue customer fact we can't use: the period is not "no customer"
            continue
        kind = _kind(s, e)
        if kind is None:
            continue
        try:
            v = float((el.text or "").strip())
        except ValueError:
            continue
        key = (s, e, member)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"period_start": s, "period_end": e, "period_kind": kind, "member": member,
                     "share_pct": round(v * 100 if v <= 1 else v, 2), "segment": dims.get("StatementBusinessSegmentsAxis")})
    own_kind = "year" if form.startswith("10-K") else "quarter"
    own = [(s, e) for s, e, _, _ in ctx.values() if e == report_date and _kind(s, e) == own_kind]
    if own:
        s, e = max(own)  # the latest start = the shortest period of that kind ending on the report date
        for r in rows:
            r["own_period"] = int((r["period_start"], r["period_end"]) == (s, e))
        if not any(r["own_period"] for r in rows) and (s, e) not in skipped:
            rows.append({"period_start": s, "period_end": e, "period_kind": own_kind, "member": None,
                         "share_pct": None, "segment": None, "own_period": 1})
    for r in rows:
        r.setdefault("own_period", 0)
    return rows


def processed_path():
    p = data_dir() / "raw_meta" / "nvda_customers_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def run(cfg: dict, http: Http) -> SourceResult:
    since = int(cfg.get("since_year", 2018))
    cap = int(cfg.get("max_filings_per_run", 40))
    pp = processed_path()
    processed = json.loads(pp.read_text()) if pp.exists() else {}
    todo = [f for f in list_filings(http, CIK, since) if f["form"] in ("10-Q", "10-K") and processed.get(f["accn"]) != PARSER_VERSION]
    todo.sort(key=lambda f: f["filed"], reverse=True)
    rows, errors = [], []
    fetched_at = utcnow().isoformat()
    for f in todo[:cap]:
        accn_nd = f["accn"].replace("-", "")
        try:
            inst = pick_instance(http.get(INDEX.format(cik=CIK, accn=accn_nd)).json())
            if not inst:
                raise ValueError("no XBRL instance")
            found = parse_instance(http.get(FILE.format(cik=CIK, accn=accn_nd, name=inst), timeout=90).content,
                                   f["report_date"], f["form"])
        except Exception as e:  # one bad filing must not stop the rest
            errors.append(f"{f['accn']}: {e}")
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{CIK}/{accn_nd}/"
        for x in found:
            if (f["accn"], x["member"]) in KNOWN_MISTAGS:
                continue
            rows.append({**x, "accn": f["accn"], "form": f["form"], "filed": f["filed"], "report_date": f["report_date"],
                         "url": url, "parser_version": PARSER_VERSION, "fetched_at": fetched_at})
        processed[f["accn"]] = PARSER_VERSION
    pp.write_text(json.dumps(processed, indent=0, sort_keys=True))
    if rows:
        df = pd.DataFrame(rows).reindex(columns=COLUMNS)
        for col in ("filed", "report_date", "period_start", "period_end"):
            df[col] = pd.to_datetime(df[col]).dt.date
        df["member"] = df["member"].fillna("")
        upsert_parquet(df, raw_dir("nvda_customers") / "nvda_customers.parquet",
                       keys=["accn", "period_start", "period_end", "member"])
    return SourceResult(rows=len(rows), last_data_date=max((r["filed"] for r in rows), default=None),
                        detail={"filings": min(len(todo), cap), "backlog": max(0, len(todo) - cap), "errors": errors[:5]})
