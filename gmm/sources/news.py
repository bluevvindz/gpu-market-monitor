"""Current-events candidates for the site's "What's moving" panel and earnings calendar.

Official sources first, one optional press index:

  sec       8-K filings of every company in companies.csv (items that can matter: results,
            agreements, leadership, Reg FD and other events) and TSMC's ad hoc 6-Ks.
  ir        Company investor-relations press-release feeds: NVIDIA, AMD, Intel, Micron.
  fedreg    The Federal Register API: Commerce (BIS) export-control rules and presidential
            documents or rules about semiconductors and tariffs. Public domain.
  gdelt     GDELT DOC 2.0 article index, restricted to a short list of established outlets,
            for supply and price stories that only appear in the press (e.g. the 2026 DRAM
            shortage). Headlines and links only; we never fetch or store article text.

Licensing: SEC filings and the Federal Register may be redistributed. Company feeds and
press articles are not ours to republish, so the site shows only a headline, a date, a
link and a one-line summary written by us. The text we read to write that summary (feed
descriptions, filing excerpts) is stored in the private directory, never on the public
data branch.

This module only collects candidates. analytics/news.py decides what is relevant, writes the
summaries and publishes. Earnings dates (past releases and announced upcoming ones) go to
raw_meta/earnings_dates.json, which holds facts only (tickers, dates, links).

Every fetch is isolated: one broken feed is reported in the result detail and the rest still
run. Waits are short (GDELT asks for one request per 5 s; we make one request per run).
"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import json
import re
import time
from urllib.parse import urlencode

import pandas as pd
from lxml import etree
from lxml import html as lhtml

from gmm.core import Http, SourceResult, data_dir, raw_dir, read_csv_config, upsert_parquet, utcnow

SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{doc}"
INDEX = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn_nd}/{accn}-index.htm"
TSMC_CIK = 1046179

IR_FEEDS = {
    "NVDA": ("NVIDIA", "https://nvidianews.nvidia.com/cats/press_release.xml"),
    "AMD": ("AMD", "https://ir.amd.com/news-events/press-releases/rss"),
    "INTC": ("Intel", "https://www.intc.com/news-events/press-releases/rss"),
    "MU": ("Micron", "https://investors.micron.com/rss/pressrelease.aspx"),
}

# 8-K items worth a look. Others (9.01 exhibits, 5.07 shareholder votes, 3.02 share
# issuance for acquisitions, 5.03 bylaw changes) never move this site's metrics.
ITEMS = {
    "1.01": "material agreement", "1.02": "agreement terminated", "2.01": "acquisition completed",
    "2.02": "quarterly results", "2.05": "restructuring", "2.06": "impairment",
    "5.02": "leadership change", "7.01": "Reg FD disclosure", "8.01": "other event",
}
# TSMC's routine 6-Ks (monthly revenue, month-end filings, financial statements, board and
# dividend notices, AGM) are already measured elsewhere or never matter here.
TSMC_ROUTINE = re.compile(r"revenue|monthend|tsm-fs|board|dividend|agm|directors|treasur|change ?of", re.I)
TSMC_EARNINGS = re.compile(r"^tsm[-_]\d{8}(x6k)?\.htm$", re.I)

FEDREG = "https://www.federalregister.gov/api/v1/documents.json"
FEDREG_TERMS = re.compile(r"semiconductor|integrated circuit|advanced comput|graphics processing|"
                          r"\bGPU|\bDRAM\b|high[- ]bandwidth memory|artificial intelligence|\bAI\b", re.I)

GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
# Established outlets only. Rumor-first sites are left out on purpose.
# Established outlets only, filtered after the query (GDELT rejects long queries). Rumor-first
# sites are left out on purpose.
GDELT_DOMAINS = ("reuters.com", "bloomberg.com", "cnbc.com", "ft.com", "wsj.com", "nikkei.com", "apnews.com",
                 "tomshardware.com", "pcgamer.com", "theverge.com", "arstechnica.com", "techpowerup.com",
                 "digitimes.com", "trendforce.com", "koreaherald.com", "joins.com", "koreatimes.co.kr",
                 "businesskorea.co.kr", "theregister.com", "eetimes.com", "techradar.com", "pcworld.com")
GDELT_QUERY = ('("memory shortage" OR "DRAM prices" OR "DRAM shortage" OR GDDR7 OR "HBM supply" OR '
               '"graphics card prices" OR "GPU prices" OR "GPU shortage") sourcelang:english')

RESULT_DATE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(20\d\d)")
ANNOUNCE = re.compile(r"to (report|announce|release)\b.*\bresults|conference call|upcoming event for financial community|"
                      r"earnings (call|webcast)|to host .*(call|webcast)", re.I)


def _id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def _text(raw: bytes | str, limit: int = 3000) -> str:
    try:
        doc = lhtml.fromstring(raw)
    except (etree.ParserError, ValueError):
        return ""
    for bad in doc.xpath("//script|//style"):
        bad.drop_tree()
    return re.sub(r"\s+", " ", doc.text_content()).strip()[:limit]


def _strip_html(s: str | None, limit: int = 1500) -> str:
    if not s:
        return ""
    return _text(f"<div>{s}</div>", limit) if "<" in s else re.sub(r"\s+", " ", s).strip()[:limit]


def _parse_date(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s.strip())
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = pd.Timestamp(s).to_pydatetime()
        except (ValueError, TypeError):
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)


def cand(source, publisher, url, title, published, *, company=None, kind, description="", meta=None):
    return {"id": _id(url), "source": source, "publisher": publisher, "company": company, "url": url,
            "title": re.sub(r"\s+", " ", title or "").strip()[:300],
            "published": published.astimezone(dt.UTC).isoformat() if published else None,
            "kind": kind, "description": description or "", "meta": json.dumps(meta or {})}


# ------------------------------------------------------------------ SEC

def after_items(text: str) -> str:
    """The body of an 8-K starts at its first 'Item N.NN'; the cover page before it is boilerplate."""
    m = re.search(r"Item\s+[1-8]\.\d\d", text)
    return text[m.start():] if m else text


def sec_filings(http: Http, since: dt.date, seen: set[str], cap: int) -> tuple[list[dict], dict]:
    out, history, fetched = [], {}, 0
    companies = read_csv_config("companies.csv") + [{"ticker": "TSM", "cik": str(TSMC_CIK), "name": "TSMC"}]
    for c in companies:
        cik, tk = int(c["cik"]), c["ticker"]
        r = http.get(SUBMISSIONS.format(cik=cik)).json()["filings"]["recent"]
        n = len(r["form"])
        items = r.get("items", [""] * n)
        for i in range(n):
            form, filed, doc = r["form"][i], r["filingDate"][i], r["primaryDocument"][i]
            accn = r["accessionNumber"][i]
            is_results = (form == "8-K" and "2.02" in (items[i] or "")) or (tk == "TSM" and form == "6-K" and TSMC_EARNINGS.match(doc))
            if is_results:
                history.setdefault(tk, []).append({"date": filed, "url": INDEX.format(cik=cik, accn_nd=accn.replace("-", ""), accn=accn)})
            if filed < since.isoformat():
                continue
            if form == "8-K":
                its = [x for x in (items[i] or "").split(",") if x in ITEMS]
                if not its:
                    continue
            elif tk == "TSM" and form == "6-K":
                if TSMC_ROUTINE.search(doc) or TSMC_EARNINGS.match(doc):
                    continue
                its = []
            else:
                continue
            url = DOC.format(cik=cik, accn_nd=accn.replace("-", ""), doc=doc)
            if _id(url) in seen:
                continue
            body = ""
            if fetched < cap:
                try:
                    body = after_items(_text(http.get(url, timeout=30).content, 20000))[:2500]
                    fetched += 1
                except Exception:  # the item still lists; analytics can decide from the title
                    body = ""
            label = ", ".join(ITEMS[x] for x in its) if its else "announcement"
            title = f"{c['name']} {form}: {label}"
            if tk == "TSM":
                m = re.search(r"(Statement|Announcement|Notice|TSMC)[^.]{10,160}", body)
                title = f"TSMC 6-K: {m.group(0).strip()}" if m else title
            out.append(cand("sec", "SEC EDGAR", url, title,
                            dt.datetime.fromisoformat(filed).replace(tzinfo=dt.UTC), company=tk, kind="filing",
                            description=body, meta={"form": form, "items": its, "accn": accn}))
    return out, history


# ------------------------------------------------------------------- IR

def parse_rss(xml: bytes) -> list[dict]:
    root = etree.fromstring(xml, parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    rows = []
    for it in root.iter("item"):
        g = {t: (it.findtext(t) or "").strip() for t in ("title", "link", "pubDate", "description")}
        rows.append({**g,
                     "categories": [c.text or "" for c in it.iter("category")]})
    return rows


def announced_date(title: str, body: str, published: dt.datetime | None) -> str | None:
    """The results date named in an 'X to report results' release (headline first, then body)."""
    for text in (title, body[:3000]):
        for m in RESULT_DATE.finditer(text or ""):
            d = dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date()
            if published is None or d >= published.date():
                return d.isoformat()
    return None


def ir_feeds(http: Http, since: dt.date, seen: set[str]) -> tuple[list[dict], list[dict], dict]:
    out, announced, status = [], [], {}
    for tk, (name, feed) in IR_FEEDS.items():
        try:
            rows = parse_rss(http.get(feed, timeout=30, retries=1).content)
        except Exception as e:
            status[tk] = f"failed: {type(e).__name__}: {str(e)[:120]}"
            continue
        status[tk] = f"ok ({len(rows)} items)"
        for r in rows:
            pub = _parse_date(r["pubDate"])
            if not r["link"] or (pub and pub.date() < since):
                continue
            desc = _strip_html(r["description"])
            if ANNOUNCE.search(r["title"]):
                body = ""
                if not RESULT_DATE.search(r["title"]):
                    try:
                        body = _text(http.get(r["link"], timeout=30, retries=1).content, 6000)
                    except Exception:
                        body = ""
                d = announced_date(r["title"], body or desc, pub)
                if d:
                    announced.append({"ticker": tk, "date": d, "url": r["link"], "headline": r["title"],
                                      "announced": pub.date().isoformat() if pub else None})
            if _id(r["link"]) in seen:
                continue
            out.append(cand("ir", name, r["link"], r["title"], pub, company=tk, kind="press_release",
                            description=desc, meta={"categories": r["categories"]}))
    return out, announced, status


# ------------------------------------------------------------- Fed Reg

def federal_register(http: Http, since: dt.date, seen: set[str]) -> list[dict]:
    base = [("per_page", "50"), ("order", "newest"), ("conditions[publication_date][gte]", since.isoformat())]
    fields = [("fields[]", f) for f in ("title", "abstract", "html_url", "publication_date", "type", "agencies", "document_number")]
    queries = [
        base + [("conditions[agencies][]", "industry-and-security-bureau"), ("conditions[type][]", "RULE")],
        base + [("conditions[term]", "semiconductor"), ("conditions[type][]", "RULE"), ("conditions[type][]", "PRESDOCU")],
        base + [("conditions[term]", "semiconductors tariff"), ("conditions[type][]", "PRESDOCU"), ("conditions[type][]", "NOTICE")],
    ]
    out, ids = [], set()
    for q in queries:
        res = http.get(f"{FEDREG}?{urlencode(q + fields)}", timeout=30, retries=1).json().get("results", [])
        for d in res:
            text = f"{d.get('title', '')} {d.get('abstract') or ''}"
            if d["html_url"] in ids or not FEDREG_TERMS.search(text) or _id(d["html_url"]) in seen:
                continue
            ids.add(d["html_url"])
            agencies = ", ".join(a.get("name", "") for a in d.get("agencies") or [] if a.get("name"))
            out.append(cand("fedreg", "Federal Register", d["html_url"], d["title"],
                            dt.datetime.fromisoformat(d["publication_date"]).replace(tzinfo=dt.UTC), kind="regulation",
                            description=_strip_html(d.get("abstract")), meta={"type": d.get("type"), "agencies": agencies}))
    return out


# --------------------------------------------------------------- GDELT

def gdelt(http: Http, seen: set[str], days: int = 7) -> list[dict]:
    q = {"query": GDELT_QUERY, "mode": "artlist", "format": "json",
         "maxrecords": "150", "timespan": f"{days}d", "sort": "datedesc"}
    url = f"{GDELT}?{urlencode(q)}"
    for _attempt in range(3):  # GDELT allows one request per 5 seconds per client (shared runner IPs hit it); ~20 s max
        r = http.get(url, timeout=30, retries=0, ok_statuses=(200, 429))
        if r.status_code == 200:
            break
        time.sleep(6)
    else:
        raise RuntimeError("GDELT rate-limited three times")
    try:
        arts = r.json().get("articles", [])
    except ValueError:  # GDELT answers malformed queries with plain text
        raise RuntimeError(f"GDELT returned non-JSON: {r.text[:120]!r}") from None
    out = []
    for a in arts:
        dom = (a.get("domain") or "").lower()
        if not a.get("url") or _id(a["url"]) in seen or not any(dom == d or dom.endswith("." + d) for d in GDELT_DOMAINS):
            continue
        pub = pd.Timestamp(a["seendate"]) if a.get("seendate") else None
        pub = (pub.tz_localize("UTC") if pub.tzinfo is None else pub.tz_convert("UTC")).to_pydatetime() if pub is not None else None
        out.append(cand("gdelt", a.get("domain", ""), a["url"], a.get("title", ""), pub, kind="press_report",
                        meta={"via": "GDELT"}))
    return out


# ----------------------------------------------------------------- run

def candidates_path():
    return raw_dir("news_candidates") / "news_candidates.parquet"


def earnings_dates_path():
    p = data_dir() / "raw_meta" / "earnings_dates.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def run(cfg: dict, http: Http) -> SourceResult:
    lookback = int(cfg.get("lookback_days", 45))
    since = (utcnow() - dt.timedelta(days=lookback)).date()
    store = candidates_path()
    old = pd.read_parquet(store) if store.exists() else pd.DataFrame(columns=["id"])
    seen = set(old["id"])
    rows, detail, errors = [], {}, []

    def attempt(name, fn):
        try:
            return fn()
        except Exception as e:  # one broken feed never stops the others
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:160]}")
            detail[name] = "failed"
            return None

    sec = attempt("sec", lambda: sec_filings(http, since, seen, int(cfg.get("max_filing_fetches", 25))))
    history = {}
    if sec:
        rows += sec[0]
        history = sec[1]
        detail["sec"] = f"ok ({len(sec[0])} new)"
    ir = attempt("ir", lambda: ir_feeds(http, since, seen))
    announced = []
    if ir:
        rows += ir[0]
        announced = ir[1]
        detail["ir"] = ir[2]
        errors += [f"ir {k}: {v}" for k, v in ir[2].items() if v.startswith("failed")]
    if cfg.get("federal_register", True):
        fr = attempt("fedreg", lambda: federal_register(http, since, seen))
        if fr is not None:
            rows += fr
            detail["fedreg"] = f"ok ({len(fr)} new)"
    if cfg.get("gdelt", True):
        gd = attempt("gdelt", lambda: gdelt(http, seen))
        if gd is not None:
            rows += gd
            detail["gdelt"] = f"ok ({len(gd)} new)"

    now = utcnow().isoformat()
    if rows:
        df = pd.DataFrame(rows)
        df["fetched_at"] = now
        df = df.drop_duplicates("id")
        upsert_parquet(df, store, keys=["id"])
    # Keep the candidate store bounded: nothing older than the lookback is ever shown.
    if store.exists():
        allc = pd.read_parquet(store)
        keep = pd.to_datetime(allc["published"], utc=True, errors="coerce") >= pd.Timestamp(since, tz="UTC") - pd.Timedelta(days=30)
        if (~keep).any():
            allc[keep].to_parquet(store, index=False)

    # Earnings dates: facts only, safe for the public data branch.
    ep = earnings_dates_path()
    prev = json.loads(ep.read_text()) if ep.exists() else {}
    if history:
        prev["history"] = {k: sorted(v, key=lambda x: x["date"]) for k, v in history.items()}
    known = {(a["ticker"], a["date"]): a for a in prev.get("announced", [])}
    known.update({(a["ticker"], a["date"]): a for a in announced})
    cutoff = (utcnow() - dt.timedelta(days=400)).date().isoformat()
    prev["announced"] = sorted((a for a in known.values() if a["date"] >= cutoff), key=lambda a: (a["date"], a["ticker"]))
    prev["updated_at"] = now
    ep.write_text(json.dumps(prev, indent=1))

    # Every feed failing is a failed run (stale alert); some failing is degraded but ok.
    feeds_ok = [k for k in ("sec", "ir", "fedreg", "gdelt") if k in detail and detail[k] != "failed"]
    if not feeds_ok:
        raise RuntimeError("every news feed failed: " + "; ".join(errors[:4]))
    detail["errors"] = errors[:8]
    detail["announced_dates"] = len(announced)
    return SourceResult(rows=len(rows), detail=detail,
                        last_data_date=max((r["published"][:10] for r in rows if r["published"]), default=None))
