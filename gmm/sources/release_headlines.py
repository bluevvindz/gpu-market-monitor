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

MONTHS = "|".join(m for m in calendar.month_name if m) + "|Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec"
ABBREV = re.compile(r"\b(Jan|Feb|Mar|Apr|Aug|Sept|Sep|Oct|Nov|Dec)\. (?=\d)")  # "Jan. 26, 2014" -> "Jan 26, 2014"
NUM = r"\$\s?([\d,]+(?:\.\d+)?)\s?(billion|million)"
# Percentages, including older releases' spelled-out "plus or minus two percent"
WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
PNUM = r"(\d+(?:\.\d+)?|" + "|".join(WORDS) + r")"
PCT = PNUM + r"\s?(?:%|percent)"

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
    # NVDA (FY2011-13): "today reported revenue of $1.0 billion for the first quarter of fiscal 2011"
    re.compile(r"reported (?:record )?revenue of " + NUM + r" for the (?:first|second|third|fourth) quarter", re.I),
    # NVDA Q4 releases lead with the year: "Quarterly revenue decreased 8.1 percent sequentially to $1.11 billion"
    re.compile(r"quarterly revenue (?:increased|decreased|grew|rose|declined|was up|was down)[^$]{0,60}? to " + NUM, re.I),
    # MU (to FY2017): "Revenues for the third quarter of fiscal 2014 were $3.98 billion"
    re.compile(r"revenues? for the (?:first|second|third|fourth) quarter of (?:fiscal )?\d{4} (?:was|were) (?:a record )?"
               + NUM, re.I),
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
    # NVDA (2013-2020): "Revenue is expected to be $940 million, plus or minus two percent."
    (re.compile(r"revenue is expected to be " + NUM + r",? plus or minus " + PCT, re.I), "pct"),
    # INTC (2010-2016): "Revenue: $12.8 billion, plus or minus $500 million." CFO commentary:
    # "Revenue is expected to be $14.3B, plus or minus $500M in the third quarter."
    (re.compile(r"revenue: " + NUM + r",? plus or minus \$\s?([\d,.]+)\s?(billion|million)", re.I), "abs"),
    (re.compile(r"(?i:revenue is expected to be) \$\s?([\d.]+)\s?(B|M),? plus or minus \$\s?([\d.]+)\s?(B|M)\b"), "abs"),
    # META (Q4 2021): "total revenue to be in a range of $31.5 billion to $34 billion"
    (re.compile(r"revenue to be in a range of " + NUM + r" to " + NUM, re.I), "range2"),
    # MU (FQ3-FQ4 2020 outlook tables): "Revenue$4.6 billion - $5.2 billion"
    (re.compile(r"outlook\s?revenue\s?" + NUM + r"\s?(?:-|–)\s?" + NUM, re.I), "range2"),
    # INTC (2023): "Forecasting third-quarter 2023 revenue of approximately $12.9 billion to $13.9 billion"
    (re.compile(r"forecasting [^.$]{0,40}revenue of approximately " + NUM + r" to " + NUM, re.I), "range2"),
]

# "quarter ended May 29, 2025"; MU's Q4: "fourth quarter and full year of fiscal 2026, which ended September 3, 2026"
# Older NVDA: "for the first quarter of fiscal 2011 ended May 2, 2010"; "fiscal 2013 ended Jan. 27, 2013"
QUARTER_END = re.compile(rf"(?:quarter|period|fiscal \d{{4}},? which|fiscal \d{{4}},?) ended ({MONTHS}) (\d{{1,2}}),? (\d{{4}})", re.I)

# A full-year block heading right before a revenue match: "2018 Annual Results•Revenue of $6.48 billion"
ANNUAL_HEADER = re.compile(r"(?:annual|full[- ]year)(?: \d{4})? (?:results|highlights)\W{0,3}$", re.I)

# INTC outlook tables (2016-2022): "Q3 2016GAAP Non-GAAP RangeRevenue$14.9 billion $14.9 billion ^ +/- $500 million",
# "Q4 2020GAAPNon-GAAPApproximatelyApproximatelyRevenue$17.4 billion$17.4 billion^", "Revenue$15-16 billion$15-16 billion".
# The quarter label must head the table, so a full-year table ("Full-Year 2017 ... Revenue$60 billion") never matches.
INTC_TABLE = re.compile(r"Q[1-4] 20\d\d\s?\*?\s?GAAP(?:(?!Full-Year)[^$]){0,50}?Revenue\s?"
                        r"\$\s?([\d.]+)(?:\s?-\s?([\d.]+))?\s?(billion|million)([^A-Za-z]{0,60}(?:billion|million)[^A-Za-z]{0,40}"
                        r"(?:million|billion)?)")
BAND = re.compile(r"\+/-\s?\$?\s?([\d,.]+)\s?(billion|million)")

# Sequential guidance in a revenue outlook sentence (AMD 2011-2017, NVDA FY2011-12), turned into dollars on the
# quarter just reported: "AMD expects revenue to increase 10 percent, plus or minus 2 percent, sequentially";
# "Revenue is expected to be down seasonally 3 to 5 percent from the first quarter";
# "Revenue is expected to be relatively flat, plus or minus two percent, from the third quarter".
SEQ_SENTENCE = re.compile(r"(?:expects? revenue to|revenue is expected to)[^.•]{0,160}?"
                          r"(?:sequentially|from the (?:first|second|third|fourth|prior|previous) quarter)[^.•]{0,40}", re.I)
SEQ_MOVE = re.compile(r"(up|down|increase|decrease)(?: seasonally| sequentially)?(?: by)?(?: approximately)? " + PNUM
                      + r"(?:\s?(?:%|percent))?(?: to " + PNUM + r")?\s?(?:%|percent)", re.I)
SEQ_FLAT = re.compile(r"(?:be|remain) (?:approximately |relatively )?flat\b(?! to)", re.I)
SEQ_BAND = re.compile(r"plus or minus " + PCT, re.I)


def _usd(num: str, unit: str) -> float:
    return float(num.replace(",", "")) * (1e9 if unit.lower() in ("billion", "b") else 1e6)


def _pnum(s: str) -> float:
    return float(WORDS.get(s.lower(), s))


def _month(s: str) -> int:
    return [m[:3].lower() for m in calendar.month_name].index(s[:3].lower())


def _precise(head: str, rounded: float, digits: str) -> float:
    """The release's own table figure for a rounded headline ("$1.0 billion" -> "$ 1,001.8" in a $-millions table).

    Only a figure inside the headline's rounding interval is taken, so the result can never contradict the
    sentence; when none is found, the rounded figure stands."""
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    half = 0.5 * 10 ** -decimals * 1e9
    for m in re.finditer(r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d)?|\d{3,}(?:\.\d)?)(?![\d,])", head):
        v = float(m.group(1).replace(",", "")) * 1e6
        if abs(v - rounded) <= half and v != rounded:
            return v
    return rounded


def _after_annual_header(head: str, m: re.Match) -> bool:
    return bool(ANNUAL_HEADER.search(head[max(0, m.start() - 40):m.start()] + re.match(r"\W*", m.group(0)).group(0)))


def _intel_table(body: str):
    m = INTC_TABLE.search(body)
    if not m:
        return None
    lo = _usd(m.group(1), m.group(3))
    hi = _usd(m.group(2), m.group(3)) if m.group(2) else lo
    band = BAND.search(m.group(4))
    if band:
        b = float(band.group(1).replace(",", "")) * (1e9 if band.group(2) == "billion" else 1e6)
        lo, hi = lo - b, hi + b
    return lo, hi


def _sequential(body: str, base: float | None):
    """Dollar range from sequential % guidance, on the reported quarter's revenue (None without it)."""
    if base is None:
        return None
    for sent in SEQ_SENTENCE.finditer(body):
        t = sent.group(0)
        if re.search(r"year|annual", t, re.I):
            continue
        band = SEQ_BAND.search(t)
        b = _pnum(band.group(1)) if band else 0.0
        mv = SEQ_MOVE.search(t)
        if mv and (not band or mv.start() < band.start()):
            sign = 1 if mv.group(1).lower() in ("up", "increase") else -1
            a = _pnum(mv.group(2))
            z = _pnum(mv.group(3)) if mv.group(3) else a
            lo, hi = sorted((sign * a, sign * z))
        elif SEQ_FLAT.search(t):
            lo = hi = 0.0
        else:
            continue
        return base * (1 + (lo - b) / 100), base * (1 + (hi + b) / 100)
    return None


def _calendar_quarter_end_before(d: dt.date) -> dt.date:
    q_month = ((d.month - 1) // 3) * 3  # last month of the previous quarter
    year = d.year if q_month else d.year - 1
    q_month = q_month or 12
    return dt.date(year, q_month, calendar.monthrange(year, q_month)[1])


def parse_headline(text: str, filed: dt.date, fiscal_year_end_month: int = 12) -> dict:
    head = ABBREV.sub(r"\1 ", re.sub(r"\s+", " ", text[:6000]))
    out: dict = {"revenue_usd": None, "period_end": None, "guide_low_usd": None, "guide_high_usd": None,
                 "parse_note": None}
    notes = []
    for pat in REVENUE:
        # skip a full-year figure in a Q4 release ("2018 Annual Results•Revenue of $6.48 billion")
        m = next((m for m in pat.finditer(head) if not _after_annual_header(head, m)), None)
        if m:
            num, unit = m.groups()[-2:]
            out["revenue_usd"] = _usd(num, unit)
            if unit.lower() == "billion" and ("." not in num or len(num.split(".")[1]) < 2):
                # "$1.0 billion" can be anything from $950M to $1.05B: take the release's own table figure
                out["revenue_usd"] = _precise(re.sub(r"\s+", " ", text[:20000]), out["revenue_usd"], num)
            break
    # A date after filing is a forward reference ("the 10-Q for the quarter ended September 27, 2014"), not this quarter
    ends = [d for d in (dt.date(int(m.group(3)), _month(m.group(1)), int(m.group(2))) for m in QUARTER_END.finditer(head))
            if d < filed]
    if ends:
        out["period_end"] = ends[0]
    elif fiscal_year_end_month in (3, 6, 9, 12):
        out["period_end"] = _calendar_quarter_end_before(filed)
    body = re.sub(r"\s+", " ", text)
    for pat, kind in GUIDANCE:
        g = pat.search(body)
        if not g:
            continue
        if kind == "pct":
            mid, pct = _usd(g.group(1), g.group(2)), _pnum(g.group(3)) / 100
            out["guide_low_usd"], out["guide_high_usd"] = mid * (1 - pct), mid * (1 + pct)
        elif kind == "abs":
            mid, band = _usd(g.group(1), g.group(2)), _usd(g.group(3), g.group(4))
            out["guide_low_usd"], out["guide_high_usd"] = mid - band, mid + band
        elif kind == "range":
            out["guide_low_usd"], out["guide_high_usd"] = _usd(g.group(1), g.group(3)), _usd(g.group(2), g.group(3))
        else:
            out["guide_low_usd"], out["guide_high_usd"] = _usd(g.group(1), g.group(2)), _usd(g.group(3), g.group(4))
        break
    if out["guide_low_usd"] is None:
        t = _intel_table(body)
        if t:
            out["guide_low_usd"], out["guide_high_usd"] = t
            if t[0] == t[1]:
                notes.append("point guidance")
    if out["guide_low_usd"] is None:
        t = _sequential(body, out["revenue_usd"])
        if t:
            out["guide_low_usd"], out["guide_high_usd"] = t
            notes.append("guidance given as sequential %, applied to reported revenue")
    if out["revenue_usd"] is None:
        notes.append("no revenue sentence matched")
    out["parse_note"] = "; ".join(notes) or None
    return out
