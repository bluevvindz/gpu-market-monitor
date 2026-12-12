"""Market events: what happened, how far the news spread, and how the stock moved against chip stocks.

Inputs
  config/events.yml                      curated events (labels Kevin has approved)
  news decisions + candidates            official items (8-K, company release, Federal Register) that
                                         the news screen scored 3: these become events automatically,
                                         labelled with their own headline and source
  raw_meta/earnings_dates.json           past results dates, used as confounders
  raw/wiki_pageviews                     attention (Wikimedia pageviews, CC0)
  raw_meta/event_spread.json             news cycle and breadth from GDELT, per curated event
  private raw/news_articles              the daily GDELT topic searches, clustered into stories

Outputs
  public  analytics/events.json          published events with their event studies
  state   analytics/events_review.json   everything else worth a look: unapproved curated events,
                                         press stories that are rumours, allegations about people or
                                         single-source, for the briefing draft's review list

Guardrails: a published label is either Kevin's approved wording or an official source's own
headline. Press stories never become events on their own; the widely covered ones are screened
like any other news candidate, and only dated, attributable corporate or policy facts covered by
several outlets can appear, labelled as press reports.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re

import pandas as pd
import yaml

from . import event_study as es
from . import export

PRICE_TICKERS = {"NVDA", "AMD", "INTC", "MU", "MSFT", "GOOGL", "AMZN", "META"}
NAMES = {"NVDA": "NVIDIA", "AMD": "AMD", "INTC": "Intel", "MU": "Micron", "TSM": "TSMC", "MSFT": "Microsoft",
         "GOOGL": "Alphabet", "AMZN": "Amazon", "META": "Meta", "SOXX": "chip stocks (SOXX)"}
WIKI = {"NVDA": ["Nvidia", "Jensen_Huang"], "AMD": ["AMD", "Lisa_Su"], "INTC": ["Intel", "Lip-Bu_Tan"],
        "MU": ["Micron_Technology"], "TSM": ["TSMC"]}
ATTN_ELEVATED = 3.0      # a day counts as "in the news cycle" at 3x the pre-event median
HIGH_ATTENTION = 10.0    # peak attention 10x baseline flags an event as high-impact
HIGH_OUTLETS = 50
# Kept with the data so the verdicts never travel without it (the site says it once per section).
CAVEAT = "Event studies measure the timing and size of a stock's move against a benchmark. They do not establish cause."
AUTO_DAYS = 400          # automatic events kept for this long
# A notice of when results will come out is not itself news: the results release is the event.
SCHEDULING = re.compile(r"\bto (report|announce|release|host)\b.*\b(results|earnings|conference call|webcast)\b"
                        r"|\b(conference call|webcast) (date|schedule)\b|\bschedules?\b.*\b(results|earnings)\b", re.I)


def _data_dir():
    from gmm.core import data_dir
    return data_dir()


def _config_dir():
    from gmm.core import CONFIG_DIR
    return CONFIG_DIR


# ------------------------------------------------------------- inputs

def curated() -> list[dict]:
    p = _config_dir() / "events.yml"
    evs = (yaml.safe_load(p.read_text()) or {}).get("events", []) if p.exists() else []
    out = []
    for e in evs:
        out.append({**e, "date": str(e["date"]), "kind": "curated", "approved": bool(e.get("approved")),
                    "after_close": bool(e.get("after_close"))})
    return out


def automatic(now: pd.Timestamp) -> list[dict]:
    """Official items the news screen scored 3: dated, attributable, with their own headline."""
    from . import news
    dp = news.decisions_path()
    if not dp.exists():
        return []
    dec = json.loads(dp.read_text())
    c = news.candidates()
    if c.empty:
        return []
    out = []
    for r in c.to_dict("records"):
        d = dec.get(r["id"])
        if not d or d["relevance"] < 3 or r["source"] not in ("sec", "ir", "fedreg") or not r.get("published"):
            continue
        if SCHEDULING.search(r.get("title") or ""):
            continue
        when = pd.Timestamp(r["published"])
        if when < now - pd.Timedelta(days=AUTO_DAYS):
            continue
        # A bare date (midnight UTC, as SEC filing dates and Federal Register issues come) is that
        # US date, not the evening before in New York.
        bare = when.tz_convert("UTC").strftime("%H:%M:%S") == "00:00:00"
        et = when.tz_convert("UTC").tz_localize(None) if bare else when.tz_convert("America/New_York")
        policy = r["source"] == "fedreg"
        tickers = ["SOXX"] if policy else ([r["company"]] if r.get("company") in PRICE_TICKERS else [])
        out.append({"id": f"auto-{r['id']}", "date": et.date().isoformat(), "kind": "official", "approved": True,
                    "after_close": (not bare) and et.hour >= 16, "tickers": tickers, "market_wide": policy,
                    "label": r["title"], "company": r.get("company"),
                    "sources": [{"publisher": r["publisher"], "url": r["url"]}], "news_kind": r["kind"]})
    # One event, one entry: a company's own release beats its 8-K for the same event (within a day).
    rank = {"press_release": 0, "rule": 0, "filing": 1}
    out.sort(key=lambda e: (e["date"], rank.get(e["news_kind"], 2)))
    kept: list[dict] = []
    for e in out:
        if any(set(k["tickers"]) == set(e["tickers"]) and abs((pd.Timestamp(k["date"]) - pd.Timestamp(e["date"])).days) <= 1
               and rank.get(k["news_kind"], 2) <= rank.get(e["news_kind"], 2) for k in kept):
            continue
        kept.append(e)
    return kept


def earnings_events() -> list[dict]:
    p = _data_dir() / "raw_meta" / "earnings_dates.json"
    if not p.exists():
        return []
    hist = json.loads(p.read_text()).get("history", {})
    return [{"id": f"earn-{tk}-{h['date']}", "date": h["date"], "tickers": [tk], "kind": "earnings",
             "label": f"{NAMES.get(tk, tk)} quarterly results", "sources": [{"publisher": "SEC EDGAR", "url": h["url"]}]}
            for tk, hs in hist.items() for h in hs]


def pageviews() -> pd.DataFrame:
    p = _data_dir() / "raw" / "wiki_pageviews" / "wiki_pageviews.parquet"
    if not p.exists():
        return pd.DataFrame(columns=["article", "ticker", "date", "views"])
    d = pd.read_parquet(p)
    d["date"] = pd.to_datetime(d["date"])
    return d


def spreads() -> dict:
    p = _data_dir() / "raw_meta" / "event_spread.json"
    return json.loads(p.read_text()) if p.exists() else {}


# ---------------------------------------------------------- measures

def attention(pv: pd.DataFrame, tickers: list[str], date: str) -> dict | None:
    """Peak Wikipedia attention around the event against a pre-event baseline, and cycle length."""
    d0 = pd.Timestamp(date)
    best = None
    for tk in tickers:
        for art in WIKI.get(tk, []):
            s = pv[pv["article"] == art].set_index("date")["views"].sort_index()
            base = s[(s.index >= d0 - pd.Timedelta(days=35)) & (s.index <= d0 - pd.Timedelta(days=8))]
            win = s[(s.index >= d0 - pd.Timedelta(days=1)) & (s.index <= d0 + pd.Timedelta(days=3))]
            if len(base) < 14 or win.empty:
                continue
            b = float(base.median())
            if b <= 0:
                continue
            peak_date = win.idxmax()
            # News cycle: consecutive calendar days at 3x baseline or more, starting from the peak and
            # extending both ways. A missing day ends the run, and a peak under 3x is no cycle at all
            # (audit 17: the AMD 3 Nov 2026 peak of 1,694 against a 4,111.5 bar is zero days, not one).
            limit = ATTN_ELEVATED * b
            start = end = None
            if float(win.max()) >= limit:
                start = end = peak_date
                for t, v in s[s.index > peak_date].items():
                    if v < limit or (t - end).days != 1:
                        break
                    end = t
                for t, v in s[s.index < peak_date].iloc[::-1].items():
                    if v < limit or (start - t).days != 1:
                        break
                    start = t
            ongoing = end is not None and end == s.index.max()
            rec = {"article": art.replace("_", " "), "baseline": round(b), "peak": int(win.max()),
                   "peak_date": peak_date.date().isoformat(), "ratio": round(float(win.max()) / b, 1),
                   "peak_window": "day -1 to day +3", "threshold": round(limit, 1),
                   "elevated_from": start.date().isoformat() if start is not None else None,
                   "elevated_to": end.date().isoformat() if end is not None else None,
                   "elevated_days": int((end - start).days) + 1 if start is not None else 0, "ongoing": bool(ongoing),
                   "daily": [{"date": t.date().isoformat(), "views": int(v)} for t, v in
                             s[(s.index >= d0 - pd.Timedelta(days=10)) & (s.index <= d0 + pd.Timedelta(days=21))].items()],
                   "source": f"https://en.wikipedia.org/wiki/{art}"}
            if best is None or rec["ratio"] > best["ratio"]:
                best = rec
    return best


def spread_summary(sp: dict | None, date: str) -> dict | None:
    if not sp or not sp.get("daily"):
        return None
    d = pd.DataFrame(sp["daily"])
    d["date"] = pd.to_datetime(d["date"])
    d0 = pd.Timestamp(date)
    pre = d[d["date"] < d0 - pd.Timedelta(days=1)]["articles"]
    base = float(pre.median()) if len(pre) else 0.0
    win = d[(d["date"] >= d0 - pd.Timedelta(days=1)) & (d["date"] <= d0 + pd.Timedelta(days=3))]
    peak = int(win["articles"].max()) if not win.empty else 0
    return {"query": sp["query"], "from": sp["from"], "to": sp["to"], "peak_articles": peak,
            "peak_date": win.loc[win["articles"].idxmax(), "date"].date().isoformat() if peak else None,
            "baseline_articles": round(base, 1), "outlets_in_sample": sp.get("outlets"),
            "countries": len(sp.get("countries", [])), "sample_articles": sp.get("sample_articles"),
            "daily": [{"date": r["date"].date().isoformat(), "articles": int(r["articles"])} for _, r in d.iterrows()],
            "source": "GDELT Project", "final": sp.get("final", False)}


def _slim(res: dict | None) -> dict | None:
    if res is None:
        return None
    return {"bench": res["bench"], "day0": res["day0"], "beta": round(res["beta"], 2),
            "resid_sd": round(res["resid_sd"], 4), "est_days": res["est_days"],
            "windows": {k: ({kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in w.items()})
                        for k, w in res["windows"].items()},
            "daily": [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()} for d in res["daily"]]}


def analyse(ev: dict, ret: pd.DataFrame, others: list[dict], pv: pd.DataFrame, sp: dict) -> dict:
    out = {k: ev.get(k) for k in ("id", "date", "label", "kind", "approved", "tickers", "sources", "after_close")}
    out["studies"] = []
    for tk in ev.get("tickers", []):
        bench, robust_bench = ("SPY", None) if tk == "SOXX" else (es.BENCH, es.ROBUST)
        main = es.study(ret, tk, dt.date.fromisoformat(ev["date"]), ev.get("after_close", False), bench=bench)
        if main is None:
            out["studies"].append({"ticker": tk, "status": "no price data"})
            continue
        rob = es.study(ret, tk, dt.date.fromisoformat(ev["date"]), ev.get("after_close", False),
                       bench=robust_bench) if robust_bench else None
        # An event that is itself a results release is not confounded by those same results.
        is_results = re.search(r"result|8-K: quarterly", ev.get("label", ""), re.I) is not None
        pool = [o for o in others if not (is_results and o.get("kind") == "earnings" and tk in o.get("tickers", [])
                                          and abs((pd.Timestamp(o["date"]) - pd.Timestamp(ev["date"])).days) <= 2)]
        conf_short = es.confounders(ev, pool, main, "m1p1")
        conf_long = es.confounders(ev, pool, main, "m1p10")
        name = NAMES.get(tk, tk)
        out["studies"].append({
            "ticker": tk, "name": name, "bench_name": es.BENCH_NAME[main["bench"]], "main": _slim(main), "robust": _slim(rob),
            "verdict": es.verdict(name, main, conf_short, rob, "m1p1"),
            "verdict_long": es.verdict(name, main, conf_long, rob, "m1p10"),
            "confounders": [{"id": c["id"], "date": c["date"], "label": c["label"]} for c in conf_long]})
    out["attention"] = attention(pv, [t for t in ev.get("tickers", []) if t in WIKI] or
                                 ([ev["company"]] if ev.get("company") in WIKI else []), ev["date"])
    out["spread"] = spread_summary(sp.get(ev.get("query") or ""), ev["date"])
    unusual = any(s.get("verdict", {}).get("status", "").startswith("unusual") for s in out["studies"])
    big_attn = bool(out["attention"] and out["attention"]["ratio"] >= HIGH_ATTENTION)
    wide = bool(out["spread"] and (out["spread"]["outlets_in_sample"] or 0) >= HIGH_OUTLETS)
    out["high_impact"] = unusual or big_attn or wide
    out["high_impact_reasons"] = [r for r, f in (("unusual move against chip stocks", unusual),
                                                 ("attention at least 10x normal", big_attn),
                                                 ("covered by 50+ outlets", wide)) if f]
    return out


# ---------------------------------------------------------- press clusters

STOP = set("a an the of to in on for and or as at by with from is are was were be has have its it this that "
           "after over amid into new says said will could may report reports".split())
TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(t: str) -> set[str]:
    return {w for w in TOKEN.findall(t.lower()) if w not in STOP and len(w) > 2}


def press_clusters(now: pd.Timestamp, days: int = 14, min_outlets: int = 3) -> list[dict]:
    """Group the daily topic-search headlines into stories; return the widely covered ones.

    Greedy single pass: a headline joins the first story whose seed headline shares at least
    35% of its words (Jaccard) and was first seen within 3 days. Breadth = distinct outlets and
    outlet countries in GDELT's article lists (capped at 250 articles per topic per day, so a
    lower bound for the biggest stories).
    """
    from gmm.core import private_dir
    from gmm.sources.news import GDELT_DOMAINS
    p = private_dir() / "raw" / "news_articles" / "news_articles.parquet"
    if not p.exists():
        return []
    a = pd.read_parquet(p)
    a["seen"] = pd.to_datetime(a["seen_at"], utc=True, errors="coerce")
    a = a[a["seen"] >= now - pd.Timedelta(days=days)].sort_values("seen")
    stories: list[dict] = []
    for r in a.to_dict("records"):
        tok = _tokens(r["title"])
        if len(tok) < 3:
            continue
        for s in stories:
            if abs((r["seen"] - s["first"]).days) <= 3 and len(tok & s["tok"]) / len(tok | s["tok"]) >= 0.35:
                s["rows"].append(r)
                break
        else:
            stories.append({"tok": tok, "first": r["seen"], "rows": [r]})
    out = []
    for s in stories:
        rows = s["rows"]
        doms = {r["domain"] for r in rows if r["domain"]}
        if len(doms) < min_outlets:
            continue
        trusted = [r for r in rows if any(r["domain"] == d or r["domain"].endswith("." + d) for d in GDELT_DOMAINS)]
        lead = (trusted or rows)[0]
        heads = list(dict.fromkeys(r["title"] for r in rows))[:6]
        out.append({
            "id": "press-" + hashlib.sha1(rows[0]["url"].encode()).hexdigest()[:12], "source": "gdelt",
            "publisher": lead["domain"], "company": None, "url": lead["url"], "title": lead["title"],
            "published": rows[0]["seen"].isoformat(), "kind": "press_cluster",
            "description": (f"Reported by {len(doms)} outlets in {len({r['country'] for r in rows if r['country']})} "
                            f"countries between {rows[0]['seen'].date()} and {rows[-1]['seen'].date()}. "
                            f"Topics: {', '.join(sorted({r['topic'] for r in rows}))}. Headlines: " + " | ".join(heads)),
            "meta": json.dumps({"outlets": len(doms), "countries": len({r["country"] for r in rows if r["country"]}),
                                "articles": len(rows), "trusted_outlets": sorted({r["domain"] for r in trusted}),
                                "last_seen": rows[-1]["seen"].isoformat()}),
        })
    return out


# --------------------------------------------------------------- main

def run(prices: pd.DataFrame, now: pd.Timestamp | None = None) -> str:
    now = now or pd.Timestamp.now(tz="UTC")
    ret = es.returns(prices)
    cur, auto = curated(), automatic(now)
    # A curated event replaces an automatic one for the same stock within two days (company releases
    # sometimes follow the news by a trading day or two).
    auto = [a for a in auto if not any(set(a["tickers"]) & set(c.get("tickers", [])) and
                                       abs((pd.Timestamp(a["date"]) - pd.Timestamp(c["date"])).days) <= 2 for c in cur)]
    everything = cur + auto + earnings_events()
    pv, sp = pageviews(), spreads()
    done = [analyse(e, ret, everything, pv, sp) for e in cur + auto]
    done.sort(key=lambda e: e["date"], reverse=True)
    # An event with no stock to measure (no price series for it yet) has nothing to show.
    public = [e for e in done if e["approved"] and e["studies"]]
    review = [e for e in done if not e["approved"]]
    from gmm.core import load_sources_config
    export.write("events", {
        "generated_at": now.isoformat(timespec="minutes"),
        "show": bool(load_sources_config().get("news", {}).get("show_events", False)),
        "method": {"benchmark": es.BENCH, "robustness": es.ROBUST, "estimation_days": list(es.EST),
                   "windows": {k: list(v) for k, v in es.WINDOWS.items()}, "alpha": es.ALPHA,
                   "attention_elevated_multiple": ATTN_ELEVATED, "primary_window": es.PRIMARY},
        "caveat": CAVEAT,
        "events": public})
    path = export.STATE / "events_review.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"generated_at": now.isoformat(timespec="minutes"), "caveat": CAVEAT, "events": review}, indent=1))
    hi = sum(e["high_impact"] for e in public)
    return f"{len(public)} events published ({hi} high-impact), {len(review)} for review"


def briefing_context(month: str) -> list[dict]:
    """Events the monthly briefing may cite, for a month (YYYY-MM).

    One row per curated event that carries a Kevin-approved `briefing` sentence:
      ticker      e.g. "NVDA" (one row per ticker)
      date        YYYY-MM-DD, the day the fact became public
      statement   one neutral sentence, checked against `source`; no allegations, no digits
      source      publisher of the primary source
      url         link to it
      coverage    [{publisher, url}] press coverage of the same event (may be empty)
    The briefing may quote `statement` only verbatim.
    """
    out = []
    for e in curated():
        b = e.get("briefing")
        if not b or not e["date"].startswith(month):
            continue
        if re.search(r"\d", b["statement"]):
            raise ValueError(f"events.yml {e['id']}: briefing statement must contain no digits")
        for tk in e.get("tickers", []):
            out.append({"ticker": tk, "date": e["date"], "statement": b["statement"],
                        "source": b["source"]["publisher"], "url": b["source"]["url"],
                        "coverage": e.get("sources", [])})
    return sorted(out, key=lambda r: (r["date"], r["ticker"]))
