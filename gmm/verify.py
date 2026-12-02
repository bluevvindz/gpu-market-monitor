"""Checks against the outside world, run after dbt and before export.

dbt tests check that the data agrees with itself. These check that it agrees
with what the companies, Valve and BLS actually published:

  golden      figures verified by hand against primary sources
              (config/golden_figures.csv) must be reproduced exactly.
  reconcile   reportable segments must add up to reported revenue.
  plausible   extreme growth in the latest quarters must be confirmed by a
              golden figure or the earnings release.
  basis       every published change is on the same basis as its value
              (the Steam 71.5% / 78% bug).
  freshness   an earnings release or 10-Q/10-K on EDGAR that the data does not
              contain yet is reported as "pending" (the NVIDIA miss).
  release     headline figures parsed from each company's latest earnings
              release (8-K exhibit 99.1) must match the data. Plain regexes per
              company, no LLM: if a release can't be parsed the check says so.
  locked      figures that have been confirmed once stay confirmed. Every
              figure matched by both the XBRL filing and the earnings release,
              and every Steam / BLS month old enough not to be revised, is
              promoted automatically to public/v1/locked_figures.json. A later
              run that publishes a different value fails, unless a newer filing
              restated it (then it warns, alerts, and re-locks the new value).
              This is how the golden set grows without anyone editing it.

A failed check HOLDS its section: export leaves that section's public files at
their last verified version, public/v1/verification.json says why and since
when, and the run is reported as degraded (which opens an alert issue).
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import os
import re
from collections.abc import Callable
from html import unescape
from pathlib import Path
from typing import Any

import pandas as pd

from gmm.core import REPO_ROOT, public_dir, utcnow

log = logging.getLogger("gmm.verify")

GOLDEN = REPO_ROOT / "config" / "golden_figures.csv"

# dataset -> (mart table, key columns: entity, item, period) and site section
DATASET_SECTION = {
    "company_quarterly": "revenue",
    "segment_revenue_quarterly": "revenue",
    "geographic_revenue_quarterly": "revenue",
    "hyperscaler_capex_quarterly": "capex",
    "gpu_vendor_share_monthly": "share",
    "gpu_model_share_monthly": "share",
    "cpu_vendor_share_monthly": "share",
    "price_indexes_monthly": "prices",
}
SECTIONS = ["revenue", "capex", "share", "prices"]
TABLE = {
    "company_quarterly": ("fct_company_quarterly", "ticker", None, "calendar_quarter"),
    "segment_revenue_quarterly": ("fct_segment_revenue_quarterly", "ticker", "segment", "calendar_quarter"),
    "hyperscaler_capex_quarterly": ("fct_hyperscaler_capex_quarterly", "ticker", None, "calendar_quarter"),
    "gpu_vendor_share_monthly": ("fct_gpu_share_monthly", "vendor", None, "month"),
    "price_indexes_monthly": ("fct_price_index_monthly", "series_id", None, "month"),
}

CIKS = {"NVDA": 1045810, "AMD": 2488, "INTC": 50863}

# Segment sums that must reconcile to reported revenue: (segments, lower, upper)
# as a ratio of revenue. Intel's segments include intersegment foundry sales,
# so it reconciles Intel Products + All other (external foundry revenue is the
# small remainder).
RECONCILE = {
    "NVDA": (["Compute & Networking (segment)", "Graphics (segment)"], 0.99, 1.01),
    "AMD": (["Data Center", "Client and Gaming", "Embedded"], 0.99, 1.01),
    "INTC": (["Intel Products (CCG + DCAI + NEX subtotal)", "All other"], 0.94, 1.01),
}

YOY_BOUNDS = (-0.60, 3.00)   # latest-quarter segment growth outside this needs confirmation


def _check(cid: str, section: str, ok: bool, detail: str, severity: str = "fail", **extra) -> dict:
    return {"id": cid, "section": section, "status": "pass" if ok else severity, "detail": detail, **extra}


def _num(v) -> float | None:
    try:
        f = float(v)
        return None if pd.isna(f) else f
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- golden set
def load_golden(path: Path | None = None) -> list[dict]:
    # GMM_GOLDEN_FILE lets the offline/CI run use a golden set that matches
    # the test fixtures instead of the real filings.
    path = Path(path or os.environ.get("GMM_GOLDEN_FILE") or GOLDEN)
    with open(path, newline="") as f:
        return [r for r in csv.DictReader(f) if r.get("dataset")]


def _rows(q, cache: dict, g: dict) -> pd.DataFrame:
    table, ecol, icol, pcol = TABLE[g["dataset"]]
    if table not in cache:
        cache[table] = q(f"select * from marts.{table}")
    df = cache[table]
    m = (df[ecol].astype(str) == g["entity"]) & (pd.to_datetime(df[pcol]) == pd.Timestamp(g["period"]))
    if icol:
        m &= df[icol].astype(str) == g["item"]
    return df[m]


def _values(rows: pd.DataFrame, field: str) -> list[float]:
    return [v for v in (_num(x) for x in rows[field]) if v is not None] if field in rows else []


def check_golden(q: Callable[[str], pd.DataFrame], golden: list[dict] | None = None) -> list[dict]:
    out, cache = [], {}
    for g in golden if golden is not None else load_golden():
        ds = g["dataset"]
        vals = _values(_rows(q, cache, g), g["field"])
        exp, tol = float(g["expected"]), float(g["tolerance"])
        label = f"{g['entity']} {g['item']} {g['field']} {g['period'][:7]}".replace("  ", " ")
        if not vals:
            out.append(_check(f"golden:{label}", DATASET_SECTION[ds], False,
                              f"{label}: missing from the data (expected {exp:g}, {g['source_url']})",
                              expected=exp, actual=None, source=g["source_url"]))
            continue
        best = min(vals, key=lambda v: abs(v - exp))
        ok = abs(best - exp) <= tol
        out.append(_check(f"golden:{label}", DATASET_SECTION[ds], ok,
                          f"{label}: data {best:g} vs source {exp:g} (tolerance {tol:g})",
                          expected=exp, actual=best, source=g["source_url"]))
    return out


# ---------------------------------------------------------------- reconciliation
def check_reconcile(q, n_quarters: int = 8) -> list[dict]:
    seg = q("select ticker, segment, calendar_quarter, revenue from marts.fct_segment_revenue_quarterly")
    co = q("select ticker, calendar_quarter, revenue from marts.fct_company_quarterly")
    out = []
    for tk, (names, lo, hi) in RECONCILE.items():
        s = seg[(seg.ticker == tk) & seg.segment.isin(names)]
        piv = s.groupby("calendar_quarter").agg(total=("revenue", "sum"), n=("segment", "nunique"))
        piv = piv[piv.n == len(names)]
        c = co[co.ticker == tk].set_index("calendar_quarter")["revenue"]
        both = piv.join(c, how="inner").sort_index().tail(n_quarters)
        for cq, r in both.iterrows():
            ratio = r["total"] / r["revenue"] if r["revenue"] else None
            ok = ratio is not None and lo <= ratio <= hi
            out.append(_check(f"reconcile:{tk}:{str(cq)[:7]}", "revenue", ok,
                              f"{tk} {str(cq)[:7]}: segments {r['total']/1e9:.2f}B vs revenue {r['revenue']/1e9:.2f}B "
                              f"(ratio {ratio:.3f}, allowed {lo}-{hi})"))
    return out


# ---------------------------------------------------------------- plausibility
def check_plausible(q, golden: list[dict] | None = None, confirmed: set | None = None) -> list[dict]:
    seg = q("select ticker, segment, segment_group, calendar_quarter, revenue_yoy "
            "from marts.fct_segment_revenue_quarterly where ticker in ('NVDA','AMD','INTC') "
            "and segment_group not in ('subtotal', 'legacy', 'unmapped')")
    golden = golden if golden is not None else load_golden()
    ok_keys = {(g["entity"], g["item"], g["period"][:7]) for g in golden if g["dataset"] == "segment_revenue_quarterly"}
    ok_keys |= confirmed or set()
    out = []
    for tk, d in seg.groupby("ticker"):
        last = sorted(pd.to_datetime(d.calendar_quarter).unique())[-2:]
        for _, r in d[pd.to_datetime(d.calendar_quarter).isin(last)].iterrows():
            y = _num(r.revenue_yoy)
            if y is None or YOY_BOUNDS[0] <= y <= YOY_BOUNDS[1]:
                continue
            key = (tk, r.segment, str(r.calendar_quarter)[:7])
            out.append(_check(f"plausible:{tk}:{r.segment}:{key[2]}", "revenue", key in ok_keys,
                              f"{tk} {r.segment} {key[2]} growth {y:+.0%} is outside {YOY_BOUNDS}; "
                              "needs a golden figure or the earnings release to confirm"))
    return out


# ---------------------------------------------------------------- basis consistency
def check_basis(q) -> list[dict]:
    """Every change column must be recomputable from the value it sits next to."""
    g = q("select * from marts.fct_gpu_share_monthly")
    out = []
    pairs = [("share_pct", "yoy_change_pp"), ("share_of_identified_pct", "identified_yoy_change_pp")]
    for val, chg in pairs:
        if chg not in g:
            out.append(_check(f"basis:{chg}", "share", False, f"{chg} missing; changes must carry their basis"))
            continue
        d = g[["month", "vendor", val, chg]].copy()
        d["month"] = pd.to_datetime(d["month"])
        prev = d[["month", "vendor", val]].assign(month=lambda x: x.month + pd.DateOffset(months=12))
        m = d.merge(prev, on=["month", "vendor"], suffixes=("", "_ya")).dropna(subset=[chg])
        bad = m[(m[val] - m[f"{val}_ya"] - m[chg]).abs() > 0.01]
        out.append(_check(f"basis:{chg}", "share", bad.empty,
                          f"{chg} is computed on {val}" if bad.empty else
                          f"{len(bad)} rows where {chg} is not {val} minus a year earlier (e.g. "
                          f"{bad.iloc[0]['vendor']} {bad.iloc[0]['month']:%Y-%m})"))
    return out


# ---------------------------------------------------------------- EDGAR freshness + releases
def _text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).replace("\xa0", " ")


def _billions(s: str) -> float:
    return float(s.replace(",", "")) * 1e9


def _millions(s: str) -> float:
    return float(s.replace(",", "")) * 1e6


# Per-company patterns for the headline numbers of an earnings release. Each
# returns {field: (value, tolerance)}; tolerance reflects the release's rounding.
def parse_release(ticker: str, text: str) -> dict[str, tuple[float, float]]:
    out: dict[str, tuple[float, float]] = {}
    if ticker == "NVDA":
        if m := re.search(r"reported revenue for the \w+ quarter ended [A-Z][a-z]+\.? \d{1,2}, \d{4},? of \$([\d.,]+) billion", text):
            out["revenue"] = (_billions(m.group(1)), 0.051e9)
        if m := re.search(r"Data Center\s*•?\s*(?:First|Second|Third|Fourth)-quarter revenue was (?:a record )?\$([\d.,]+) billion", text):
            out["segment:Data Center"] = (_billions(m.group(1)), 0.051e9)
    elif ticker == "AMD":
        if m := re.search(r"Revenue \(\$M\)\s*\$\s*([\d,]+)", text):
            out["revenue"] = (_millions(m.group(1)), 0.6e6)
        if m := re.search(r"Data Center segment revenue (?:in the quarter )?was (?:a record )?\$([\d.,]+) billion", text):
            out["segment:Data Center"] = (_billions(m.group(1)), 0.051e9)
    elif ticker == "INTC":
        if m := re.search(r"(?:First|Second|Third|Fourth)-quarter revenue was \$([\d.,]+) billion", text):
            out["revenue"] = (_billions(m.group(1)), 0.051e9)
        if m := re.search(r"Data Center and AI \(DCAI\)\s*\$?([\d.,]+)(?: billion)?", text):
            out["segment:Data Center and AI"] = (_billions(m.group(1)), 0.051e9)
    return out


def edgar_filings(http, cik: int) -> list[dict]:
    j = http.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json").json()
    r = j["filings"]["recent"]
    n = len(r["form"])
    return [{"form": r["form"][i], "filed": r["filingDate"][i], "report_date": r.get("reportDate", [""] * n)[i],
             "accn": r["accessionNumber"][i], "items": (r.get("items") or [""] * n)[i] or "",
             "doc": r.get("primaryDocument", [""] * n)[i]} for i in range(n)]


def release_text(http, cik: int, accn: str) -> str | None:
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/"
    items = [i["name"] for i in http.get(base + "index.json").json()["directory"]["item"]]
    cands = [n for n in items if n.lower().endswith(".htm") and not re.match(r"R\d+\.htm", n)
             and re.search(r"99|pr\.htm|release", n, re.I) and not re.search(r"slide|cfo|commentary", n, re.I)]
    if not cands:
        return None
    return _text(http.get(base + cands[0]).text)


def check_edgar(q, http, today: dt.date | None = None) -> tuple[list[dict], list[dict], set]:
    """Freshness + release cross-check. Returns (checks, pending, confirmed keys)."""
    today = today or utcnow().date()
    co = q("select ticker, period_end, calendar_quarter, revenue from marts.fct_company_quarterly "
           "where ticker in ('NVDA','AMD','INTC')")
    seg = q("select ticker, segment, period_end, calendar_quarter, revenue from marts.fct_segment_revenue_quarterly "
            "where ticker in ('NVDA','AMD','INTC')")
    checks, pending, confirmed = [], [], set()
    for tk, cik in CIKS.items():
        try:
            fl = edgar_filings(http, cik)
        except Exception as e:  # network trouble is not a data error
            checks.append(_check(f"freshness:{tk}", "revenue", False, f"could not read EDGAR filings: {e}", "warn"))
            continue
        mine = co[(co.ticker == tk) & co.revenue.notna()]
        last_end = pd.to_datetime(mine.period_end).max().date() if not mine.empty else dt.date(1900, 1, 1)
        # periodic reports on EDGAR for a period we don't have yet, filed over a day ago
        for f in fl:
            if f["form"] in ("10-Q", "10-K") and f["report_date"] and dt.date.fromisoformat(f["report_date"]) > last_end:
                late = (today - dt.date.fromisoformat(f["filed"])).days >= 1
                checks.append(_check(f"freshness:{tk}:{f['accn']}", "revenue", not late,
                                     f"{tk} {f['form']} for period ending {f['report_date']} (filed {f['filed']}) "
                                     "is on EDGAR but not in the data", "warn"))
        earnings = [f for f in fl if f["form"] == "8-K" and "2.02" in f["items"]]
        if not earnings:
            continue
        e = earnings[0]
        filed = dt.date.fromisoformat(e["filed"])
        # the quarter a release covers ended 2-10 weeks before it was filed
        cand = mine[(pd.to_datetime(mine.period_end).dt.date > filed - dt.timedelta(days=75)) &
                    (pd.to_datetime(mine.period_end).dt.date < filed)]
        try:
            text = release_text(http, cik, e["accn"])
        except Exception as ex:
            checks.append(_check(f"release:{tk}", "revenue", False, f"could not fetch release {e['accn']}: {ex}", "warn"))
            continue
        figs = parse_release(tk, text or "")
        if "revenue" not in figs:
            checks.append(_check(f"release:{tk}", "revenue", False,
                                 f"{tk} release {e['accn']} ({e['filed']}): headline revenue not found; patterns need updating",
                                 "warn"))
            continue
        if cand.empty:
            pending.append({"ticker": tk, "announced": e["filed"], "accn": e["accn"],
                            "release_figures": {k: v[0] for k, v in figs.items()},
                            "note": "Results announced; quarterly figures appear once the 10-Q/10-K is filed."})
            continue
        row = cand.sort_values("period_end").iloc[-1]
        cq = str(row.calendar_quarter)[:7]
        for field, (val, tol) in figs.items():
            if field == "revenue":
                actual = _num(row.revenue)
            else:
                s = seg[(seg.ticker == tk) & (seg.segment == field.split(":", 1)[1]) &
                        (pd.to_datetime(seg.period_end) == pd.to_datetime(row.period_end))]
                actual = _num(s.revenue.dropna().iloc[0]) if not s.revenue.dropna().empty else None
            ok = actual is not None and abs(actual - val) <= tol
            src = f"https://www.sec.gov/Archives/edgar/data/{cik}/{e['accn'].replace('-', '')}/"
            lock = None
            if ok:
                seg_name = field.split(":", 1)[1] if field.startswith("segment:") else ""
                lock = {"dataset": "segment_revenue_quarterly" if seg_name else "company_quarterly",
                        "entity": tk, "item": seg_name, "period": str(row.calendar_quarter)[:10], "field": "revenue",
                        "expected": actual, "tolerance": max(0.5e6, abs(actual) * 1e-4),
                        "origin": f"XBRL and earnings release {e['accn']} agree", "source_url": src}
            checks.append(_check(f"release:{tk}:{field}:{cq}", "revenue", ok,
                                 f"{tk} {field} {cq}: data {actual if actual is None else f'{actual/1e9:.3f}B'} "
                                 f"vs earnings release {val/1e9:.3f}B ({e['accn']})", lock=lock))
            if ok and field.startswith("segment:"):
                confirmed.add((tk, field.split(":", 1)[1], cq))
    return checks, pending, confirmed


# ---------------------------------------------------------------- locked figures
LOCKED_FILE = "locked_figures.json"
# Sources that never revise a published month once it is this many months old:
# Valve does not revise past surveys; BLS CPI (not seasonally adjusted) is final
# on release and PPI is final after four months.
LOCK_AFTER_MONTHS = {"gpu_vendor_share_monthly": ("share_pct", 2, 0.005, "https://store.steampowered.com/hwsurvey"),
                     "price_indexes_monthly": ("index_value", 6, 0.0005, "https://www.bls.gov/data/")}


def _key(g: dict) -> tuple:
    return (g["dataset"], g["entity"], g.get("item") or "", str(g["period"])[:10], g["field"])


def load_locked() -> list[dict]:
    try:
        return json.loads((public_dir() / LOCKED_FILE).read_text())["figures"]
    except Exception:
        return []


def _new_steam_copies(q, g: dict) -> bool:
    """True when a survey copy of g's month was fetched on or after the day it was locked."""
    try:
        df = q("select max(fetched_at) as f from staging.stg_steam_survey "
               f"where section = 'ALL VIDEO CARDS' and month = date '{str(g['period'])[:10]}'")
    except Exception:
        return False
    f = df["f"].iloc[0] if len(df) else None
    return f is not None and not pd.isna(f) and str(f)[:10] >= str(g["locked_on"])[:10]


def check_locked(q, locked: list[dict], today: str) -> tuple[list[dict], list[dict]]:
    """Locked figures must still be reproduced. Returns (checks, updated locks)."""
    out, keep, cache = [], [], {}
    unchanged: dict[str, int] = {}
    for g in locked:
        ds = g["dataset"]
        rows = _rows(q, cache, g)
        vals = _values(rows, g["field"])
        exp, tol = float(g["expected"]), float(g["tolerance"])
        label = f"{g['entity']} {g.get('item') or ''} {g['field']} {str(g['period'])[:7]}".replace("  ", " ")
        best = min(vals, key=lambda v: abs(v - exp)) if vals else None
        if best is not None and abs(best - exp) <= tol:
            keep.append(g)
            unchanged[ds] = unchanged.get(ds, 0) + 1
            continue
        # A newer filing may legitimately restate a quarter. That is news, not a
        # bug: warn (which alerts), and lock the restated value.
        restated = False
        if best is not None and ds == "segment_revenue_quarterly" and "is_restated" in rows:
            restated = bool(rows["is_restated"].fillna(False).any())
        if best is not None and ds == "company_quarterly" and "last_filed" in rows:
            lf = pd.to_datetime(rows["last_filed"]).max()
            restated = pd.notna(lf) and lf.date().isoformat() > str(g["locked_on"])[:10]
        # Steam history comes from archived copies of the survey page; each copy lists only the
        # models above a threshold. When the backfill finds another copy of a locked month, the
        # month gains models it was missing, so its vendor sums move. That is more complete data,
        # not a revision: re-lock it, recorded as a passing check.
        if best is not None and ds == "gpu_vendor_share_monthly" and _new_steam_copies(q, g):
            keep.append({**g, "expected": best, "locked_on": today,
                         "origin": f"re-locked after more archived copies of the month were found (was {exp:g})"})
            out.append(_check(f"locked:{label}", DATASET_SECTION[ds], True,
                              f"{label}: more archived survey copies found since {g['locked_on']}, "
                              f"{exp:g} -> {best:g}; re-locked"))
            continue
        if restated:
            keep.append({**g, "expected": best, "locked_on": today, "origin": f"restated (was {exp:g})"})
            out.append(_check(f"locked:{label}", DATASET_SECTION[ds], False,
                              f"{label}: restated by a newer filing, {exp:g} -> {best:g}; re-locked", "warn"))
            continue
        keep.append(g)
        out.append(_check(f"locked:{label}", DATASET_SECTION[ds], False,
                          f"{label}: was confirmed as {exp:g} on {g['locked_on']} ({g['origin']}), data now "
                          f"{'missing' if best is None else f'{best:g}'}",
                          expected=exp, actual=best, source=g.get("source_url")))
    # one summary line per dataset keeps verification.json readable
    out += [_check(f"locked:{ds}", DATASET_SECTION[ds], True, f"{n} locked {ds} figures unchanged")
            for ds, n in unchanged.items()]
    return out, keep


def promote(q, checks: list[dict], locked: list[dict], held: set[str], today: str) -> list[dict]:
    """Add newly confirmed figures to the locked set. Nothing is promoted from a
    section that failed a check in this run."""
    have = {_key(g) for g in locked}
    new = []

    def add(g):
        if DATASET_SECTION[g["dataset"]] in held or _key(g) in have:
            return
        have.add(_key(g))
        new.append({**g, "locked_on": today})

    for c in checks:
        if c["status"] == "pass" and c.get("lock"):
            add(c["lock"])
    for ds, (field, age, tol, url) in LOCK_AFTER_MONTHS.items():
        table, ecol, icol, pcol = TABLE[ds]
        df = q(f"select {ecol}, {pcol}, {field} from marts.{table} where {field} is not null")
        if df.empty:
            continue
        months = pd.to_datetime(df[pcol])
        cutoff = months.max() - pd.DateOffset(months=age)
        for (_, r), m in zip(df[months <= cutoff].iterrows(), months[months <= cutoff], strict=True):
            add({"dataset": ds, "entity": str(r[ecol]), "item": "", "period": m.date().isoformat(), "field": field,
                 "expected": float(r[field]), "tolerance": tol,
                 "origin": f"published by the source; not revised after {age} months", "source_url": url})
    return locked + new


# ---------------------------------------------------------------- orchestration
def previous() -> dict:
    p = public_dir() / "verification.json"
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def summarize(checks: list[dict], pending: list[dict], prev: dict, now: str) -> dict:
    sections: dict[str, Any] = {}
    for s in SECTIONS:
        fails = [c for c in checks if c["section"] == s and c["status"] == "fail"]
        warns = [c for c in checks if c["section"] == s and c["status"] == "warn"]
        before = (prev.get("sections") or {}).get(s, {})
        if fails:
            since = before.get("since") if before.get("status") == "held" else now
            sections[s] = {"status": "held", "since": since,
                           "reason": f"{len(fails)} check(s) failed, e.g. {fails[0]['detail']}",
                           "failed": [c["id"] for c in fails]}
        else:
            sections[s] = {"status": "ok", "warnings": [c["detail"] for c in warns]}
    return {"generated_at": now, "sections": sections, "pending_results": pending,
            "counts": {k: sum(c["status"] == k for c in checks) for k in ("pass", "fail", "warn")},
            "checks": checks,
            "about": "Checks of published data against primary sources; see gmm/verify.py and config/golden_figures.csv."}


def run(q, http=None, write: bool = True) -> dict:
    golden = load_golden()
    now = utcnow()
    checks = check_golden(q, golden) + check_reconcile(q) + check_basis(q)
    lock_checks, locked = check_locked(q, load_locked(), now.date().isoformat())
    checks += lock_checks
    pending, confirmed = [], set()
    if http is not None:
        ec, pending, confirmed = check_edgar(q, http)
        checks += ec
    checks += check_plausible(q, golden, confirmed)
    result = summarize(checks, pending, previous(), now.isoformat())
    held_now = {s for s, v in result["sections"].items() if v["status"] == "held"}
    before = len(locked)
    locked = promote(q, checks, locked, held_now, now.date().isoformat())
    result["locked"] = {"total": len(locked), "added_this_run": len(locked) - before}
    for c in checks:
        c.pop("lock", None)
    if write:
        (public_dir() / "verification.json").write_text(json.dumps(result, indent=1, default=str))
        (public_dir() / LOCKED_FILE).write_text(json.dumps(
            {"about": "Figures confirmed once (by a second source, or final at the source) that every later run "
                      "must reproduce. Maintained automatically by gmm/verify.py.",
             "figures": locked}, indent=0, default=str))
    held = [s for s, v in result["sections"].items() if v["status"] == "held"]
    log.info("verification: %s; held sections: %s", result["counts"], held or "none")
    return result
