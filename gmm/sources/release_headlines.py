"""Headline numbers from earnings press releases (8-K Exhibit 99.1).

A quarter is public on release day, often weeks before the 10-Q (NVIDIA
released its October 2026 quarter on Nov 17 and had not filed the 10-Q two
weeks later). These parsers pull total revenue, the quarter end and next-quarter
revenue guidance from the release text. Results are flagged
basis='press_release' downstream and checked against XBRL once the 10-Q lands.

Patterns are deliberately narrow: a release that matches none of them yields
None rather than a guess.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

MONTHS = "|".join(m for m in calendar.month_name if m)
NUM = r"\$\s?([\d,]+(?:\.\d+)?)\s?(billion|million)"

REVENUE = [
    # NVIDIA: "reported revenue for the third quarter ended October 26, 2025, of $57.0 billion"
    re.compile(r"revenue for the [^.$]{0,120}? of " + NUM, re.I),
    # GOOGL: "Consolidated Alphabet revenues [in Q3 2025] increased 16%, or 15% in constant currency, to $102.3 billion"
    re.compile(r"(?:consolidated alphabet |total )revenues?(?: in Q\d \d{4})? (?:increased|decreased|grew|rose|declined)"
               r"[^$]{0,80}? to " + NUM, re.I),
    # MSFT/META/INTC/MU: "Revenue was $77.7 billion"; AMD: "Record revenue of $9.2 billion". Must start a
    # sentence, bullet or clause, so "hedging gains related to revenue were $150 million" does not match.
    re.compile(r"(?:^|[.•▪–—:“\"]\s?)(?:total |record |quarterly |third-quarter |second-quarter |first-quarter |"
               r"fourth-quarter |quarter |fourth quarter |third quarter |second quarter |first quarter |"
               r"we delivered )*revenues? (?:was|were|of|totaled) (?:a record )?" + NUM, re.I),
    # AMZN: "Net sales increased 13% to $180.2 billion in the third quarter"
    re.compile(r"net sales (?:increased|decreased|grew|rose|declined)[^$]{0,40}? to " + NUM, re.I),
]

GUIDANCE = [
    # NVIDIA: "Revenue is expected to be $65.0 billion, plus or minus 2%."
    (re.compile(r"revenue is expected to be " + NUM + r",? plus or minus (\d+(?:\.\d+)?)%", re.I), "pct"),
    # AMD (Q4 2026): "expects revenue to be approximately $17 billion, plus or minus 3%"
    (re.compile(r"revenue to be approximately " + NUM + r",? plus or minus (\d+(?:\.\d+)?)%", re.I), "pct"),
    # AMD: "expects revenue to be approximately $9.6 billion, plus or minus $300 million"
    (re.compile(r"revenue to be approximately " + NUM + r",? plus or minus \$\s?([\d,.]+)\s?(billion|million)", re.I),
     "abs"),
    # META: "total revenue to be in the range of $56-59 billion"
    (re.compile(r"revenue to be in the range of \$\s?([\d.]+)\s?(?:billion )?(?:-|–|to)\s?\$?([\d.]+)\s?(billion|million)",
                re.I), "range"),
    # INTC: "Forecasting fourth-quarter 2026 revenue of $15.0 billion to $16.0 billion"
    (re.compile(r"forecasting [^.$]{0,40}revenue of " + NUM + r" to " + NUM, re.I), "range2"),
    # MU: "Revenue$61.5 billion ± $1.5 billion" (outlook table)
    (re.compile(r"revenue\s?" + NUM + r"\s?±\s?\$\s?([\d,.]+)\s?(billion|million)", re.I), "abs"),
    # AMZN: "Net sales are expected to be between $206.0 billion and $213.0 billion"
    (re.compile(r"(?:net sales|revenue) (?:are|is) expected to be between " + NUM + r" and " + NUM, re.I), "range2"),
]

# "quarter ended May 29, 2025"; MU's Q4: "fourth quarter and full year of fiscal 2026, which ended September 3, 2026"
QUARTER_END = re.compile(rf"(?:quarter|period|fiscal \d{{4}},? which) ended ({MONTHS}) (\d{{1,2}}),? (\d{{4}})", re.I)


def _usd(num: str, unit: str) -> float:
    return float(num.replace(",", "")) * (1e9 if unit.lower() == "billion" else 1e6)


def _calendar_quarter_end_before(d: dt.date) -> dt.date:
    q_month = ((d.month - 1) // 3) * 3  # last month of the previous quarter
    year = d.year if q_month else d.year - 1
    q_month = q_month or 12
    return dt.date(year, q_month, calendar.monthrange(year, q_month)[1])


def parse_headline(text: str, filed: dt.date, fiscal_year_end_month: int = 12) -> dict:
    head = re.sub(r"\s+", " ", text[:6000])
    out: dict = {"revenue_usd": None, "period_end": None, "guide_low_usd": None, "guide_high_usd": None,
                 "parse_note": None}
    for pat in REVENUE:
        m = pat.search(head)
        if m:
            out["revenue_usd"] = _usd(*m.groups()[-2:])
            break
    m = QUARTER_END.search(head)
    if m:
        month = list(calendar.month_name).index(m.group(1).capitalize())
        out["period_end"] = dt.date(int(m.group(3)), month, int(m.group(2)))
    elif fiscal_year_end_month in (3, 6, 9, 12):
        out["period_end"] = _calendar_quarter_end_before(filed)
    body = re.sub(r"\s+", " ", text)
    for pat, kind in GUIDANCE:
        g = pat.search(body)
        if not g:
            continue
        if kind == "pct":
            mid, pct = _usd(g.group(1), g.group(2)), float(g.group(3)) / 100
            out["guide_low_usd"], out["guide_high_usd"] = mid * (1 - pct), mid * (1 + pct)
        elif kind == "abs":
            mid, band = _usd(g.group(1), g.group(2)), _usd(g.group(3), g.group(4))
            out["guide_low_usd"], out["guide_high_usd"] = mid - band, mid + band
        elif kind == "range":
            out["guide_low_usd"], out["guide_high_usd"] = _usd(g.group(1), g.group(3)), _usd(g.group(2), g.group(3))
        else:
            out["guide_low_usd"], out["guide_high_usd"] = _usd(g.group(1), g.group(2)), _usd(g.group(3), g.group(4))
        break
    if out["revenue_usd"] is None:
        out["parse_note"] = "no revenue sentence matched"
    return out
