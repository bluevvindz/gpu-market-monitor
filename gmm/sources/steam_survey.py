"""Steam Hardware & Software Survey scraper (live page + Wayback backfill).

The survey has no API. Each page (videocard, processormfg) shows several
sections, each a table of items x the last five months, where months are
labelled without a year ("JUL".."NOV"). We anchor the year from the
snapshot date: the right-most column is the most recent month that is not
after the snapshot month.

Every snapshot is stored as long rows (snapshot, section, item, month, pct)
so the same month seen in several snapshots can be cross-checked for
revisions; the raw HTML is archived gzipped for reproducibility.
"""
from __future__ import annotations

import datetime as dt
import re

import pandas as pd
from lxml import html as lxml_html

from gmm.core import Http, SourceError, SourceResult, raw_dir, save_html, upsert_parquet, utcnow

PAGES = {
    "videocard": "https://store.steampowered.com/hwsurvey/videocard/",
    "processormfg": "https://store.steampowered.com/hwsurvey/processormfg/",
    # Combined page: one month per capture, used for the Language category (a
    # control for sampling swings, e.g. Simplified Chinese share).
    "main": "https://store.steampowered.com/hwsurvey/Steam-Hardware-Software-Survey-Welcome-to-Steam",
}
MAIN_CATEGORIES = {"Language": "LANGUAGE"}
MONTH_NAMES = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"], start=1)}
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}
PCT_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*%")
COLUMNS = ["snapshot_id", "snapshot_at", "origin", "page", "section", "item", "vendor_hint",
           "month", "pct", "fetched_at"]


def _cls(el) -> str:
    return el.get("class") or ""


def _text(el) -> str:
    return re.sub(r"\s+", " ", el.text_content()).strip()


def anchor_months(labels: list[str], snapshot: dt.date) -> list[dt.date]:
    """Map ['JUL',..,'NOV'] to dates. The right-most column is the latest month
    not after the snapshot month; each earlier label is the nearest earlier month
    with that name. Valve occasionally skips a month (e.g. NOV DEC JAN MAR), so
    gaps are allowed, but a column more than 6 months before its neighbour is
    rejected as a parse error."""
    nums = []
    for lab in labels:
        n = MONTHS.get(lab[:3].upper())
        if n is None:
            raise SourceError(f"unrecognised month header {lab!r} in {labels}")
        nums.append(n)
    last = nums[-1]
    year = snapshot.year if last <= snapshot.month else snapshot.year - 1
    out = [dt.date(year, last, 1)]
    for n in reversed(nums[:-1]):
        nxt = out[0]
        y = nxt.year if n < nxt.month else nxt.year - 1
        d = dt.date(y, n, 1)
        if (nxt.year - d.year) * 12 + nxt.month - d.month > 6:
            raise SourceError(f"implausible month headers: {labels}")
        out.insert(0, d)
    return out


def parse_page(page_html: str, snapshot: dt.date) -> list[dict]:
    doc = lxml_html.fromstring(page_html)
    container = doc.get_element_by_id("sub_stats", None)
    if container is None:
        raise SourceError("survey layout changed: #sub_stats not found")
    rows: list[dict] = []
    section, headers, months = None, [], []
    for el in container:
        c = _cls(el)
        if "col_header" in c and "substats_col_left" in c:
            section, headers, months = _text(el).upper(), [], []
        elif "col_header" in c and ("substats_col_month" in c):
            headers.append(_text(el).upper())
        elif "substats_row" in c and section:
            if headers and not months:
                months = anchor_months(headers, snapshot)
            cells = [ch for ch in el if "substats_col" in _cls(ch)]
            left = [ch for ch in cells if "substats_col_left" in _cls(ch)]
            vals = [ch for ch in cells if re.search(r"substats_col_month(?!_last_chg)", _cls(ch))]
            if not left or not months:
                continue
            item = _text(left[0])
            img = left[0].xpath(".//img/@src")
            vendor_hint = None
            if img:
                m = re.search(r"hws_([a-z]+)\.png", img[0])
                vendor_hint = m.group(1) if m else None
            for d, v in zip(months, vals[-len(months):], strict=False):  # right-aligned; new items may lack early months
                mm = PCT_RE.search(_text(v))
                if mm:
                    rows.append({"section": section, "item": item, "vendor_hint": vendor_hint,
                                 "month": d, "pct": float(mm.group(1))})
    if not rows:
        raise SourceError("survey layout changed: no rows parsed")
    return rows


def parse_main_page(page_html: str) -> list[dict]:
    """The combined survey page: survey month from the H1, then each wanted
    category's rows (header row holds the top item, details hold the rest)."""
    doc = lxml_html.fromstring(page_html)
    h1 = next((_text(h) for h in doc.iter("h1") if "Survey" in _text(h)), "")
    m = re.search(r"Survey:\s*([A-Z][a-z]+)\s+(\d{4})", h1)
    if not m or m.group(1) not in MONTH_NAMES:
        raise SourceError(f"survey layout changed: no month in main-page title {h1[:80]!r}")
    month = dt.date(int(m.group(2)), MONTH_NAMES[m.group(1)], 1)
    rows = []
    for row in doc.xpath('//div[contains(concat(" ", @class, " "), " stats_row ")][@id]'):
        left = row.xpath('./div[contains(@class, "stats_col_left")]')
        section = MAIN_CATEGORIES.get(_text(left[0])) if left else None
        if not section:
            continue
        cat = row.get("id").removesuffix("_stats_row")
        pairs = [(row.xpath('./div[contains(@class, "stats_col_mid")]//span[1]'),
                  row.xpath('./div[contains(@class, "stats_col_right") and not(contains(@class, "right2"))]//span[1]'))]
        details = doc.get_element_by_id(f"{cat}_details", None)
        if details is not None:
            mids = details.xpath('./div[contains(@class, "stats_col_mid")]')
            rights = details.xpath('./div[contains(@class, "stats_col_right") and not(contains(@class, "right2"))]')
            pairs += [([a], [b]) for a, b in zip(mids, rights, strict=False)]
        for mid, right in pairs:
            if not mid or not right:
                continue
            pct = PCT_RE.search(_text(right[0]))
            item = _text(mid[0])
            if pct and item:
                rows.append({"section": section, "item": item, "vendor_hint": None, "month": month,
                             "pct": float(pct.group(1))})
    if not rows:
        raise SourceError("survey layout changed: no Language rows on the main page")
    return rows


def store_snapshot(page: str, html_text: str, snapshot_at: dt.datetime, origin: str) -> int:
    snap_id = f"{origin}_{page}_{snapshot_at:%Y%m%d%H%M%S}"
    parsed = parse_main_page(html_text) if page == "main" else parse_page(html_text, snapshot_at.date())
    if page == "videocard" and not any(r["section"] == "ALL VIDEO CARDS" for r in parsed):
        raise SourceError("survey layout changed: ALL VIDEO CARDS section missing")
    fetched_at = utcnow().isoformat()
    df = pd.DataFrame(parsed)
    df["snapshot_id"], df["snapshot_at"], df["origin"] = snap_id, snapshot_at.isoformat(), origin
    df["page"], df["fetched_at"] = page, fetched_at
    df = df[COLUMNS]
    save_html("steam_survey", snap_id, html_text)
    upsert_parquet(df, raw_dir("steam_survey") / f"{origin}_{page}.parquet",
                   keys=["snapshot_id", "section", "item", "month"])
    return len(df)


def run(cfg: dict, http: Http) -> SourceResult:
    now = utcnow()
    total, latest = 0, None
    for page, url in PAGES.items():
        r = http.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; gpu-market-monitor)",
                                   "Cookie": "Steam_Language=english; birthtime=0"})
        n = store_snapshot(page, r.text, now, "live")
        total += n
    df = pd.read_parquet(raw_dir("steam_survey") / "live_videocard.parquet")
    latest = str(df["month"].max())
    return SourceResult(rows=total, last_data_date=latest)
