"""Broad news search and attention, once a day.

Three feeds, all free and licensed for this use:

  topics     GDELT DOC 2.0 article lists for the topics that move this market (leadership changes
             at the chipmakers, export controls, tariffs, memory supply, GPU launches and cuts,
             Big Tech AI capex). We keep headline, link, outlet, outlet country and the time GDELT
             first saw the article. No article text is fetched or stored. GDELT's terms allow any
             use with attribution ("GDELT Project"). The article list stays in the private
             directory; only our own aggregates (counts of articles, outlets and countries) and
             headlines with links reach the site.
  pageviews  Wikimedia daily pageviews for the companies and their CEOs. The data is CC0, so the
             daily series are written to the public raw directory.
  spread     For each event in config/events.yml: GDELT's daily article count for the event's
             query (the news cycle) and the outlets and countries that covered it (breadth).
             Refreshed while the event is under 30 days old, then frozen.

GDELT asks for at most one request per 5 seconds and rate-limits GitHub's shared runner IPs
(429). We space requests 30 s apart (faster callers on the
shared IPs get 429s) and back off once; topics run stalest first, so a run cut short still covers
every topic within two days. All GDELT calls share a time budget (gdelt_budget_s, default five
minutes); whatever is left over is skipped and retried on the next run.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import pandas as pd
import yaml

from gmm.core import CONFIG_DIR, Http, SourceResult, data_dir, log, raw_dir, upsert_parquet, utcnow

GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
PAGEVIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
             "{article}/daily/{start}/{end}")
UA = {"User-Agent": "gpu-market-monitor/0.1 (+https://github.com/bluevvindz/gpu-market-monitor)"}

# One short query per topic: GDELT rejects long queries. English-language coverage only, so that
# headlines can be screened; breadth across countries is still measured (outlet country).
TOPICS = {
    "leadership": '(Nvidia OR AMD OR Intel OR Micron OR TSMC) (CEO OR "chief executive")',
    "export_controls": '"export controls" (chips OR semiconductors OR Nvidia OR GPUs)',
    "tariffs": "tariffs (semiconductors OR chips OR GPUs)",
    "memory": '(HBM OR DRAM OR GDDR7 OR "memory prices" OR "memory shortage")',
    "gpu": '("graphics card" OR GeForce OR Radeon) (launch OR delay OR price OR shortage)',
    "capex": '(capex OR "capital spending" OR "data center") (Microsoft OR Alphabet OR Amazon OR Meta) AI',
}
# Companies and their CEOs; an event's attention is read from the matching articles.
WIKI = {"NVDA": ["Nvidia", "Jensen_Huang"], "AMD": ["AMD", "Lisa_Su"], "INTC": ["Intel", "Lip-Bu_Tan"],
        "MU": ["Micron_Technology"], "TSM": ["TSMC"]}

SPACING_S = 30.0          # GitHub runners share IPs; GDELT answers 429 to faster callers
BACKOFF_S = (45,)


def articles_path() -> Path:
    return raw_dir("news_articles") / "news_articles.parquet"


def spread_path() -> Path:
    return data_dir() / "raw_meta" / "event_spread.json"


def pageviews_path() -> Path:
    return raw_dir("wiki_pageviews") / "wiki_pageviews.parquet"


def load_events() -> list[dict]:
    p = CONFIG_DIR / "events.yml"
    return (yaml.safe_load(p.read_text()) or {}).get("events", []) if p.exists() else []


class Gdelt:
    """Polite GDELT client: requests spaced SPACING_S apart, backs off on 429."""

    def __init__(self, http: Http, sleep=time.sleep, spacing: float = SPACING_S, budget_s: float = 300):
        self.http, self.sleep, self.spacing, self.last = http, sleep, spacing, 0.0
        self.calls, self.deadline = 0, time.monotonic() + budget_s

    def get(self, params: dict) -> dict:
        url = f"{GDELT}?{urlencode({**params, 'format': 'json'})}"
        for wait in (*BACKOFF_S, None):
            if time.monotonic() > self.deadline:   # whatever is left waits for tomorrow's run
                raise RuntimeError("GDELT time budget used up")
            gap = self.spacing - (time.monotonic() - self.last)
            if gap > 0 and self.calls:
                self.sleep(gap)
            self.last, self.calls = time.monotonic(), self.calls + 1
            r = self.http.get(url, timeout=30, retries=0, ok_statuses=(200, 429), headers=UA)
            log.info("gdelt %s %s -> %s", params.get("mode"), params.get("query", "")[:40], r.status_code)
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError:  # GDELT answers malformed or empty queries with plain text
                    if not r.text.strip():
                        return {}
                    raise RuntimeError(f"GDELT returned non-JSON: {r.text[:120]!r}") from None
            if wait is None:
                break
            self.sleep(wait)
        raise RuntimeError("GDELT rate-limited after backoff")


def _seen(s: str | None) -> str | None:
    if not s:
        return None
    t = pd.Timestamp(s)
    return (t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")).isoformat()


def topic_state_path() -> Path:
    return data_dir() / "raw_meta" / "news_search_topics.json"


def topic_articles(g: Gdelt, days: int) -> tuple[list[dict], dict]:
    """Stalest topics first, so a run cut short by rate limits still covers every topic over two days."""
    sp = topic_state_path()
    last = json.loads(sp.read_text()) if sp.exists() else {}
    rows, detail = [], {}
    for topic in sorted(TOPICS, key=lambda t: last.get(t, "")):
        q = TOPICS[topic]
        try:
            doc = g.get({"query": f"{q} sourcelang:english", "mode": "artlist", "maxrecords": "250",
                         "timespan": f"{days}d", "sort": "hybridrel"})
        except Exception as e:
            detail[topic] = f"failed: {type(e).__name__}: {str(e)[:100]}"
            continue
        arts = [a for a in doc.get("articles", []) if a.get("url") and a.get("title")]
        detail[topic] = f"ok ({len(arts)})"
        last[topic] = utcnow().isoformat(timespec="minutes")
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(last, indent=1, sort_keys=True))
        for a in arts:
            rows.append({"id": hashlib.sha1(a["url"].encode()).hexdigest()[:16], "topic": topic, "url": a["url"],
                         "title": a["title"].strip(), "domain": outlet(a["url"], a.get("domain", "")),
                         "country": a.get("sourcecountry") or "", "seen_at": _seen(a.get("seendate"))})
    return rows, detail


def pageviews(http: Http, start: dt.date, end: dt.date) -> list[dict]:
    rows = []
    for ticker, arts in WIKI.items():
        for art in arts:
            url = PAGEVIEWS.format(article=quote(art, safe=""), start=start.strftime("%Y%m%d"), end=end.strftime("%Y%m%d"))
            r = http.get(url, timeout=30, headers=UA, ok_statuses=(200, 404))
            for x in (r.json().get("items", []) if r.status_code == 200 else []):
                rows.append({"article": art, "ticker": ticker, "date": dt.datetime.strptime(x["timestamp"][:8], "%Y%m%d").date(),
                             "views": int(x["views"])})
    return rows


def query_spread(g: Gdelt, query: str, start: dt.date, end: dt.date, english_only: bool = False) -> dict:
    """GDELT's daily article count for a query (the news cycle) and the outlets and countries in a
    sample of up to 250 articles (breadth, a lower bound)."""
    span = {"startdatetime": start.strftime("%Y%m%d000000"), "enddatetime": end.strftime("%Y%m%d235959")}
    q = f"{query} sourcelang:english" if english_only else query
    tl = g.get({"query": q, "mode": "timelinevolraw", **span})
    series = []
    for s in tl.get("timeline", []):
        if s.get("series") == "Article Count":
            series = [{"date": f"{p['date'][:4]}-{p['date'][4:6]}-{p['date'][6:8]}", "articles": int(p["value"]),
                       "all_articles": int(p.get("norm", 0))} for p in s.get("data", [])]
    arts = g.get({"query": q, "mode": "artlist", "maxrecords": "250", "sort": "hybridrel", **span}).get("articles", [])
    doms = sorted({outlet(a.get("url", ""), a.get("domain", "")) for a in arts if a.get("domain")})
    countries = sorted({a.get("sourcecountry") for a in arts if a.get("sourcecountry")})
    return {"query": query, "from": start.isoformat(), "to": end.isoformat(), "daily": series,
            "sample_articles": len(arts), "outlets": len(doms), "countries": countries,
            "fetched_at": utcnow().isoformat(timespec="minutes")}


# Syndication networks publish one story under dozens of local-sounding domains. Counting each as
# an outlet would overstate breadth, so they collapse to one.
SYNDICATION = [(re.compile(r"/news/\d{9}/"), "Big News Network")]


def outlet(url: str, domain: str) -> str:
    for pat, name in SYNDICATION:
        if pat.search(url or ""):
            return name
    return (domain or "").lower()


def run(cfg: dict, http: Http, sleep=time.sleep) -> SourceResult:
    if getattr(http, "offline", False):   # fixtures: no politeness waits
        sleep = lambda s: None  # noqa: E731
    g = Gdelt(http, sleep=sleep, spacing=float(cfg.get("gdelt_spacing_s", SPACING_S)),
              budget_s=float(cfg.get("gdelt_budget_s", 300)))
    detail, errors, n = {}, [], 0
    today = utcnow().date()

    # 1. Topic searches. Two days back so that a late or failed run leaves no gap.
    if cfg.get("topics", True):
        arts, detail["topics"] = topic_articles(g, int(cfg.get("topic_days", 2)))
        errors += [f"{k}: {v}" for k, v in detail["topics"].items() if v.startswith("failed")]
        if arts:
            df = pd.DataFrame(arts).drop_duplicates("id")
            df["fetched_at"] = utcnow().isoformat()
            p = articles_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            allr = upsert_parquet(df, p, keys=["id"])
            keep = pd.to_datetime(allr["seen_at"], utc=True, errors="coerce") >= pd.Timestamp(today, tz="UTC") - pd.Timedelta(days=60)
            if (~keep).any():
                allr[keep].to_parquet(p, index=False)
            n += len(df)

    # 2. Wikipedia pageviews: the last 120 days, so an event's baseline is always available.
    if cfg.get("pageviews", True):
        try:
            pv = pageviews(http, today - dt.timedelta(days=int(cfg.get("pageview_days", 120))), today - dt.timedelta(days=1))
            if pv:
                upsert_parquet(pd.DataFrame(pv), pageviews_path(), keys=["article", "date"])
                n += len(pv)
            detail["pageviews"] = f"ok ({len(pv)})"
        except Exception as e:
            detail["pageviews"] = "failed"
            errors.append(f"pageviews: {type(e).__name__}: {str(e)[:120]}")

    # 3. Spread of curated events: one pair of GDELT calls per query, covering every event that uses
    # it (a week before the first to three weeks after the last). Refreshed daily until final.
    sp = spread_path()
    spread = json.loads(sp.read_text()) if sp.exists() else {}
    groups: dict[str, list[dict]] = {}
    for ev in load_events():
        if ev.get("query"):
            groups.setdefault(ev["query"], []).append(ev)
    for query, evs in groups.items():
        days = [dt.date.fromisoformat(str(e["date"])) for e in evs]
        start, final_end = min(days) - dt.timedelta(days=7), max(days) + dt.timedelta(days=21)
        prev = spread.get(query, {})
        if prev.get("final") or str(prev.get("fetched_at", ""))[:10] == today.isoformat():
            continue
        try:
            rec = query_spread(g, query, start, min(final_end, today), any(e.get("english_only") for e in evs))
            rec["final"] = today > final_end
            rec["events"] = [e["id"] for e in evs]
            spread[query] = rec
        except Exception as e:
            errors.append(f"spread {query[:30]}: {type(e).__name__}: {str(e)[:120]}")
    if spread:
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(spread, indent=1))
    detail["gdelt_requests"] = g.calls
    detail["errors"] = errors[:8]
    if n == 0 and errors:
        raise RuntimeError("news search: every feed failed: " + "; ".join(errors[:4]))
    return SourceResult(rows=n, detail=detail, last_data_date=today.isoformat())
