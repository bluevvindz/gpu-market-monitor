"""Micron's own statements of how its DRAM average selling price (ASP) moved.

Micron's 10-Q and 10-K MD&A say, every quarter, how DRAM sales changed and why,
e.g. "Sales of DRAM products increased 74%, primarily due to a mid-60% range
increase in average selling prices". There is no free DRAM price index we may
republish (TrendForce/DRAMeXchange are licensed), so this is the price side of
the memory squeeze: the largest US memory maker's audited filing, parsed by
code, with the exact sentence and filing URL kept next to every number.

Ranges are kept as ranges ("mid-60%" -> 64..66), never collapsed silently.
"""
from __future__ import annotations

import json
import re

import pandas as pd
from lxml import html as lhtml

from gmm.core import Http, SourceResult, data_dir, raw_dir, upsert_parquet, utcnow

CIK = 723125
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{doc}"
PARSER_VERSION = 2  # 2: "low-teens" read as 10-13%, not 13-14%
ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}

# "low-single-digit percent range", "mid-60% range", "high-teen percentage", "low-double-digit"
_RANGE = re.compile(
    r"(?P<pos>low|mid|high)(?:[- ]to[- ](?P<pos2>low|mid|high))?[- ]"
    r"(?P<what>single[- ]digit|double[- ]digit|teens?|\d{2,3}\s?%?)", re.I)
# "approximately 20%", "an approximate 180%", "over 20%", "by approximately 20%", "20%"
_NUM = re.compile(r"(?P<q>approximate(?:ly)?|about|over|more than|nearly|almost)?\s*(?P<n>\d{1,3})\s?%", re.I)
_BOUNDS = {"low": (0, 3), "mid": (4, 6), "high": (7, 9)}


_WORD_RANGES = {
    "single": {"low": (1, 3), "mid": (4, 6), "high": (7, 9)},
    "double": {"low": (10, 13), "mid": (14, 16), "high": (17, 19)},
    # "low-teens" = 10-13, like "low-40%" = 40-43. Micron's own FY2024 sentence pins it: DRAM sales +60% on
    # mid-40% bit growth leaves ~10-11% for "a low-teen percentage range increase in average selling prices".
    "teen": {"low": (10, 13), "mid": (14, 16), "high": (17, 19)},
}


def phrase_bounds(phrase: str) -> tuple[float, float] | None:
    """Magnitude words -> (low, high) percent. None when the phrase isn't a magnitude we know."""
    m = _RANGE.search(phrase)
    if m:
        pos, pos2 = m.group("pos").lower(), (m.group("pos2") or m.group("pos")).lower()
        what = m.group("what").lower().replace(" ", "-")
        for key, table in _WORD_RANGES.items():
            if what.startswith(key):
                return float(table[pos][0]), float(table[pos2][1])
        base = int(re.sub(r"\D", "", what))
        if base % 10:  # "high-75%" isn't a phrase Micron uses; don't guess
            return None
        return float(base + _BOUNDS[pos][0]), float(base + _BOUNDS[pos2][1])
    m = _NUM.search(phrase)
    if m:
        n, q = float(m.group("n")), (m.group("q") or "").lower()
        if q in ("over", "more than"):
            return n, n + 5
        if q in ("nearly", "almost"):
            return n - 3, n
        if q.startswith("approx") or q == "about":
            return n - 1, n + 1
        return n, n
    return None


_TAIL = re.compile(r"^\s*(?:percent(?:age)?)?\s*(?:point)?\s*(?:range)?\s*$", re.I)


def _adjacent(before: str) -> str | None:
    """The magnitude phrase that ends right before 'increase in average selling prices', if any.

    Only a phrase directly attached counts: 'increased 20% primarily due to an approximate 20%'
    must read the second 20%, not the sales change."""
    best = None
    for rx in (_RANGE, _NUM):
        for m in rx.finditer(before):
            if _TAIL.match(before[m.end():]) and (best is None or m.end() > best.end()):
                best = m
    if best is None:
        return None
    # keep a leading qualifier ("approximate", "over") for _NUM
    q = re.search(r"(approximate(?:ly)?|about|over|more than|nearly|almost)\s*$", before[:best.start()], re.I)
    return before[q.start() if q else best.start():]


def asp_change(dram_text: str) -> dict | None:
    """From the 'Sales of DRAM products ...' passage, the ASP direction and magnitude."""
    # Clauses: "... due to A and B", "..., partially offset by C"
    clauses = re.split(r",?\s+(?:partially offset by|and|as well as)\s+|;\s*", dram_text)
    for c in clauses:
        if not re.search(r"average selling price", c, re.I):
            continue
        # Magnitude phrase sits before "increase/decrease in average selling prices", or after "prices by ..."
        m = re.search(r"(.{0,80}?)\b(increases?|decreases?|declines?)\s+in\s+average selling prices?(.{0,40})", c, re.I)
        if not m:
            continue
        before, word, after = m.group(1), m.group(2).lower(), m.group(3)
        phrase = _adjacent(before) or after
        b = phrase_bounds(phrase)
        if not b:
            return {"asp_low": None, "asp_high": None, "asp_phrase": phrase.strip(), "direction": word}
        sign = -1 if word.startswith(("decrease", "decline")) else 1
        lo, hi = sorted((sign * b[0], sign * b[1]))
        return {"asp_low": lo, "asp_high": hi, "asp_phrase": phrase.strip(" ,"), "direction": word}
    return None


_PERIOD = r"(?:the\s+(first|second|third|fourth)\s+quarter\s+of\s+(\d{4})|(\d{4}))"
_TOTAL = re.compile(r"Total revenue for " + _PERIOD + r"\s+(?:increased|decreased)\s+\d+%\s+(?:as\s+)?compared\s+to\s+" + _PERIOD, re.I)
_DRAM_INLINE = re.compile(r"Sales of DRAM products in " + _PERIOD + r"\s+(increased|decreased)\s+(\d+)%\s+(?:as\s+)?compared\s+to\s+" + _PERIOD, re.I)
_DRAM = re.compile(r"Sales of DRAM products\s+(increased|decreased)\s+(\d+)%", re.I)


def _period(q, y, fy) -> tuple[int, int]:
    return (int(y), ORD[q.lower()]) if q else (int(fy), 0)


def _passage(text: str, start: int) -> str:
    end = len(text)
    for stop in (re.compile(r"Sales of NAND", re.I), re.compile(r"•"), re.compile(r"Total revenue for", re.I)):
        m = stop.search(text, start + 20)
        if m:
            end = min(end, m.start())
    return text[start:min(end, start + 700)]


def parse_filing(text: str) -> list[dict]:
    """Every DRAM sales/ASP statement in one filing, with the periods it compares."""
    text = re.sub(r"\s+", " ", text)
    out = []
    for m in _TOTAL.finditer(text):
        cur, ref = _period(m.group(1), m.group(2), m.group(3)), _period(m.group(4), m.group(5), m.group(6))
        nxt = _TOTAL.search(text, m.end())
        window = text[m.end(): nxt.start() if nxt else m.end() + 3000]
        d = _DRAM.search(window)
        if not d:
            continue
        passage = _passage(window, d.start())
        out.append(_row(cur, ref, d.group(1), d.group(2), passage))
    for d in _DRAM_INLINE.finditer(text):  # older form: "Sales of DRAM products in the third quarter of 2024 increased 13% as compared to ..."
        cur, ref = _period(d.group(1), d.group(2), d.group(3)), _period(d.group(6), d.group(7), d.group(8))
        out.append(_row(cur, ref, d.group(4), d.group(5), _passage(text, d.start())))
    seen, uniq = set(), []
    for r in out:
        k = (r["fiscal_year"], r["fiscal_quarter"], r["compare_fy"], r["compare_fq"])
        if k not in seen and r["asp_low"] is not None:
            seen.add(k)
            uniq.append(r)
    return uniq


def _row(cur, ref, direction, pct, passage) -> dict:
    a = asp_change(passage) or {"asp_low": None, "asp_high": None, "asp_phrase": None, "direction": None}
    if cur[1] == 0:
        basis = "fy"
    elif ref == ((cur[0], cur[1] - 1) if cur[1] > 1 else (cur[0] - 1, 4)):
        basis = "qoq"
    elif ref == (cur[0] - 1, cur[1]):
        basis = "yoy"
    else:
        basis = "other"
    sales = float(pct) * (-1 if direction.lower() == "decreased" else 1)
    return {"fiscal_year": cur[0], "fiscal_quarter": cur[1], "compare_fy": ref[0], "compare_fq": ref[1], "basis": basis,
            "dram_sales_change_pct": sales, "asp_low": a["asp_low"], "asp_high": a["asp_high"],
            "asp_phrase": a["asp_phrase"], "sentence": passage.strip()[:600]}


def clean_text(raw: bytes) -> str:
    doc = lhtml.fromstring(raw)
    for bad in doc.xpath("//script|//style|//*[local-name()='header']"):
        bad.drop_tree()
    return doc.text_content()


def processed_path():
    p = data_dir() / "raw_meta" / "micron_dram_processed.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def run(cfg: dict, http: Http) -> SourceResult:
    since = str(cfg.get("since", "2019-01-01"))
    cap = int(cfg.get("max_filings_per_run", 30))
    pp = processed_path()
    processed = json.loads(pp.read_text()) if pp.exists() else {}
    r = http.get(SUBMISSIONS.format(cik=CIK)).json()["filings"]["recent"]
    todo = [{"accn": a, "form": f, "filed": d, "doc": p, "report_date": rd}
            for a, f, d, p, rd in zip(r["accessionNumber"], r["form"], r["filingDate"], r["primaryDocument"], r["reportDate"], strict=True)
            if f in ("10-Q", "10-K") and d >= since and processed.get(a) != PARSER_VERSION]
    todo.sort(key=lambda f: f["filed"], reverse=True)
    rows, errors = [], []
    fetched_at = utcnow().isoformat()
    for f in todo[:cap]:
        url = DOC.format(cik=CIK, accn_nd=f["accn"].replace("-", ""), doc=f["doc"])
        try:
            found = parse_filing(clean_text(http.get(url, timeout=90).content))
        except Exception as e:  # one bad filing must not stop the rest
            errors.append(f"{f['accn']}: {e}")
            continue
        for x in found:
            rows.append({**x, "accn": f["accn"], "form": f["form"], "filed": f["filed"], "report_date": f["report_date"],
                         "url": url, "parser_version": PARSER_VERSION, "fetched_at": fetched_at})
        processed[f["accn"]] = PARSER_VERSION
    pp.write_text(json.dumps(processed, indent=0, sort_keys=True))
    if rows:
        df = pd.DataFrame(rows)
        for col in ("filed", "report_date"):
            df[col] = pd.to_datetime(df[col]).dt.date
        upsert_parquet(df, raw_dir("micron_dram_asp") / "micron_dram_asp.parquet",
                       keys=["fiscal_year", "fiscal_quarter", "compare_fy", "compare_fq", "accn"])
    return SourceResult(rows=len(rows), last_data_date=max((r["filed"] for r in rows), default=None),
                        detail={"filings": min(len(todo), cap), "backlog": max(0, len(todo) - cap), "errors": errors[:5]})
