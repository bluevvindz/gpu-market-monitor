"""'What's moving': pick the few current events that matter to this site, and an earnings calendar.

Input: candidates collected by gmm/sources/news.py (private dir) and raw_meta/earnings_dates.json.
Output: public/v1/analytics/news.json and earnings_calendar.json.

How an item gets on the site
  1. A small Claude model (SCREEN_MODEL) reads each new candidate once (headline plus the feed or
     filing text) and scores its relevance to the metrics this site tracks, 0-3. Most corporate
     press releases score 0 or 1. Nothing it writes is published.
  2. Only items scoring 2+ are shown; press reports (GDELT) need a 3 and are always labelled as
     press reports, unconfirmed.
  3. The one-line summary is written by the larger model (MODEL), only for items scoring 2+, in
     its own words, and code checks it: every number in it
     must appear in the source text, it may not copy a long run of the source's words, and it has
     a length cap. A summary that fails is dropped and the item shows its headline only.
  4. Every item links to its source. Nothing here feeds a number into the site or the briefing.

Without Claude credentials a conservative rule set decides (results releases, export-control rules,
leadership changes at the tracked chipmakers), with no summaries, and those items are re-read by
Claude once it is available.

Stale handling: news.json carries generated_at and the time the feeds last succeeded. If the feeds
have not succeeded for STALE_HOURS the item list is emptied and the site says when it last updated;
the site also hides the list client-side when the page itself is older than that.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

import pandas as pd

from . import export

# Two stages, to keep cost down: a small model screens every candidate (relevance only, nothing it
# writes is published), and the larger model writes the one-line summary for the few items kept.
SCREEN_MODEL = os.getenv("GMM_NEWS_SCREEN_MODEL", "claude-haiku-5-5")
MODEL = os.getenv("GMM_NEWS_MODEL", "claude-opus-5-5")      # writes published wording
EFFORT = os.getenv("GMM_NEWS_EFFORT", "low")
WINDOW_DAYS = 30          # items older than this leave the panel
STALE_HOURS = 48
MAX_ITEMS = 12
MAX_PRESS = 3
MAX_NEW_PER_RUN = 60      # cost cap: candidates read by Claude per run (backlog drains next run)
BATCH = 20
DECIDER_VERSION = 5       # bump when the prompt or rubric changes: items are re-read

AFFECTS = {
    "gpu_prices": "Retail GPU prices",
    "memory": "Memory supply and prices",
    "dc_revenue": "Data-center revenue",
    "gaming_revenue": "Gaming and PC revenue",
    "capex": "Big Tech capex",
    "supply": "Wafer and packaging supply",
    "export_controls": "Export controls",
    "gamer_share": "What gamers run",
}
COMPANIES = {"NVDA": "NVIDIA", "AMD": "AMD", "INTC": "Intel", "MU": "Micron", "TSM": "TSMC",
             "MSFT": "Microsoft", "GOOGL": "Alphabet", "AMZN": "Amazon", "META": "Meta"}
CALENDAR_ORDER = ["NVDA", "AMD", "INTC", "MU", "TSM", "MSFT", "GOOGL", "AMZN", "META"]
CHIPMAKERS = {"NVDA", "AMD", "INTC", "MU", "TSM"}

SCREEN = """You screen news for GPU Market Monitor, a public site for analysts that tracks whether AI data-center demand is squeezing PC gamers.
The site measures: retail GPU prices versus launch MSRP (Amazon US); NVIDIA, AMD and Intel revenue by segment (data center, gaming, client); quarterly capital spending of Microsoft, Alphabet, Amazon and Meta; Micron as the memory-supply proxy; TSMC monthly revenue; GPU vendor share on Steam; and its own quarterly revenue forecasts.

For each ITEM decide whether an analyst following those metrics should see it in the site's short "What's moving" list.
relevance:
 3 = directly moves or explains a tracked metric: quarterly results or guidance of a tracked company; a GPU launch, price change, production cut or shortage; DRAM, HBM or GDDR supply or pricing; an export-control or tariff rule covering AI chips, GPUs or memory; a CEO change at NVIDIA, AMD, Intel, Micron or TSMC, or that company's board announcing an investigation involving its CEO; a major capex or AI data-center commitment by Microsoft, Alphabet, Amazon or Meta.
 2 = useful context an analyst would want this month, but it moves no tracked number by itself.
 1 = tangential.
 0 = noise: executives' personal matters (only a resulting leadership change counts, and only once), product marketing, partnerships and collaborations without figures, research or software announcements, conferences, awards, debt or share offerings, routine governance, anything about other industries.
Be strict. Most corporate press releases are 0 or 1. When unsure between two scores, pick the lower.
affects: up to two of: gpu_prices, memory, dc_revenue, gaming_revenue, capex, supply, export_controls, gamer_share. Leave it empty when the item bears on none of them directly (a leadership change, for example).
uncertain: true when the item reports something unconfirmed (rumour, "reportedly", unnamed sources) or is mainly a forecast or plan rather than something that happened.
claim: what kind of claim the item makes. "official" = the company or a government says it in its own release, filing or rule. "reported_fact" = the press reports a dated corporate or policy fact that is attributed on the record (a company statement, a filing, a named official). "rumor" = unnamed sources, "reportedly", "in talks", leaks. "allegation" = accusations or claims about a person's conduct. "opinion" = analysis, commentary, previews, forecasts.
why: at most 15 words on why it matters to the tracked metrics (internal, not published).
Some ITEMs are press stories (kind "press_cluster"): many outlets' headlines grouped together, with the count of outlets and countries. Judge the story the headlines describe.
Return only JSON matching the schema, with one entry per ITEM id."""

WRITE = """You write one-line summaries for the "What's moving" list of GPU Market Monitor, a public site for analysts.
For each ITEM write summary: one sentence of at most 30 words, in plain English and your own words, saying what happened according to the ITEM text only. Never add a name, date, cause or consequence that is not in the ITEM text. Use no figures at all (no amounts, percentages or counts written in digits), and do not describe sizes or growth in words either ("doubled", "record", "sharply"): the site's data pages carry the verified numbers, and the list links to the source. Spell out or skip regulatory codes and jargon (say "countries under arms embargoes", not "D:5"). Do not copy more than six consecutive words from the text. No speculation and no "this could". If the headline already says everything the text supports, or the text is too thin to summarise accurately, return "".
Return only JSON matching the schema, with one entry per ITEM id."""


def _schema(fields: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["items"],
            "properties": {"items": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["id", *fields],
                "properties": {"id": {"type": "string"}, **fields}}}}}


SCREEN_SCHEMA = _schema({"relevance": {"type": "integer"}, "affects": {"type": "array", "items": {"type": "string"}},
                         "uncertain": {"type": "boolean"},
                         "claim": {"type": "string", "enum": ["official", "reported_fact", "rumor", "allegation", "opinion"]},
                         "why": {"type": "string"}})
WRITE_SCHEMA = _schema({"summary": {"type": "string"}})

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
WORD = re.compile(r"[a-z0-9']+")


# ------------------------------------------------------------- paths

def _data_dir():
    from gmm.core import data_dir
    return data_dir()


def candidates() -> pd.DataFrame:
    from gmm.core import table_root
    p = table_root("news_candidates") / "news_candidates.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame()


def decisions_path():
    export.STATE.mkdir(parents=True, exist_ok=True)
    return export.STATE / "news_decisions.json"


def feed_status() -> dict:
    p = _data_dir() / "state.json"
    s = json.loads(p.read_text()).get("sources", {}).get("news", {}) if p.exists() else {}
    return {"last_success_at": s.get("last_success_at"), "status": s.get("status"), "detail": s.get("detail") or {}}


def show_on_site() -> bool:
    from gmm.core import load_sources_config
    return bool(load_sources_config().get("news", {}).get("show_on_site", False))


# ------------------------------------------------------------ guards

def _nums(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(s or "")}


def check_summary(summary: str, source_text: str, body: str | None = None) -> str | None:
    """Why a summary can't be published, or None when it can.

    Numbers are checked against headline + body; copying only against the body, the text we
    read but don't republish (restating the headline, which is shown anyway, is harmless)."""
    if not summary:
        return None
    if len(summary.split()) > 40:
        return "too long"
    # Figures belong to the verified data pages, not to news summaries. Years are fine.
    figures = {n for n in _nums(summary) if not re.fullmatch(r"(19|20)\d\d", n)}
    if figures:
        return f"contains figures: {sorted(figures)}"
    sw, tw = WORD.findall(summary.lower()), WORD.findall((source_text if body is None else body).lower())
    grams = {tuple(tw[i:i + 8]) for i in range(len(tw) - 7)}
    if any(tuple(sw[i:i + 8]) in grams for i in range(len(sw) - 7)):
        return "copies the source"
    plain = summary.replace("\u2019", "'").replace("\u2018", "'")  # the site lint reads curly quotes as straight
    for rule in COPY_LINT:
        if m := rule["re"].search(plain):
            return f"reads as machine-written ({rule['id']}: {m.group(0)!r})"
    return None


# The site's copy lint (site/scripts/copy-lint.mjs) fails a deploy on these patterns, so a summary
# that trips one is dropped here instead, like any other failing summary.
COPY_LINT = [{**r, "re": re.compile(r["pattern"], re.I)} for r in json.loads(
    (Path(__file__).resolve().parents[1] / "site" / "scripts" / "copy-lint-rules.json").read_text(encoding="utf-8"))["rules"]]


# -------------------------------------------------------------- rules

RESULTS = re.compile(r"(reports?|announces?).{0,60}(financial )?results|financial results for", re.I)
HOT = re.compile(r"geforce|radeon|\barc\b|graphics card|\bgpu|\bdram\b|\bhbm|gddr|memory|export|tariff|chief executive|\bceo\b", re.I)


def rule_decision(c: dict) -> dict:
    meta = json.loads(c.get("meta") or "{}")
    title, rel, affects = c.get("title", ""), 0, []
    if c["source"] == "sec" and "2.02" in meta.get("items", []):
        rel, affects = 3, ["dc_revenue" if c.get("company") in CHIPMAKERS else "capex"]
    elif c["source"] == "sec" and "5.02" in meta.get("items", []) and c.get("company") in CHIPMAKERS:
        rel = 2
    elif c["source"] == "ir" and RESULTS.search(title):
        rel, affects = 3, ["dc_revenue"]
    elif c["source"] == "ir" and HOT.search(title):
        rel = 2
    elif c["source"] == "fedreg" and meta.get("type") == "Rule" and "Industry and Security" in meta.get("agencies", ""):
        rel, affects = 3, ["export_controls"]
    return {"relevance": rel, "affects": affects, "summary": "", "uncertain": c["source"] == "gdelt",
            "claim": "official" if c["source"] != "gdelt" else "rumor", "why": "rule", "decided_by": "rules"}


# -------------------------------------------------------------- Claude

def _source_text(c: dict) -> str:
    return f"{c.get('title', '')}\n{c.get('description', '')}"


def ask_claude(batch: list[dict], stage: str = "screen") -> tuple[dict[str, dict], dict]:
    """One Claude call for a batch. stage "screen" scores relevance; "write" drafts summaries."""
    from . import briefing, llm_auth

    model, system, schema = ((SCREEN_MODEL, SCREEN, SCREEN_SCHEMA) if stage == "screen"
                             else (MODEL, WRITE, WRITE_SCHEMA))
    payload = {"ITEMS": [{"id": c["id"], "source": c["publisher"], "kind": c["kind"], "company": c.get("company"),
                          "date": (c.get("published") or "")[:10], "headline": c["title"],
                          "text": (c.get("description") or "")[:1800]} for c in batch]}
    modes, last = llm_auth.available(), None
    for i, mode in enumerate(modes):
        try:
            msg = llm_auth.client(mode).messages.create(
                model=model, max_tokens=8000, system=system,
                output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": json.dumps(payload, separators=(",", ":"))}])
        except Exception as e:
            last = e
            if i + 1 < len(modes):
                continue
            raise
        if msg.stop_reason != "end_turn":
            raise RuntimeError(f"model stopped early: {msg.stop_reason}")
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        out = {r["id"]: r for r in json.loads(text)["items"] if isinstance(r, dict) and "id" in r}
        p_in, p_out = briefing.PRICE_PER_MTOK.get(model, (0.0, 0.0))
        u = msg.usage
        return out, {"model": model, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                     "cost_usd": (u.input_tokens * p_in + u.output_tokens * p_out) / 1e6}
    raise RuntimeError(f"no Claude credentials ({last})")


def _add_usage(stats: dict, usage: dict) -> None:
    m = stats["tokens"].setdefault(usage["model"], {"input": 0, "output": 0, "calls": 0})
    m["input"] += usage["input_tokens"]
    m["output"] += usage["output_tokens"]
    m["calls"] += 1
    stats["cost_usd"] = round(stats["cost_usd"] + usage["cost_usd"], 5)


def decide(cands: pd.DataFrame, decisions: dict, use_llm: bool, now: pd.Timestamp) -> dict:
    """Decide every undecided candidate inside the window. Returns run stats."""
    stats = {"new": 0, "by_claude": 0, "by_rules": 0, "summaries": 0, "summary_dropped": 0, "cost_usd": 0.0,
             "tokens": {}, "errors": []}
    if cands.empty:
        return stats
    pub = pd.to_datetime(cands["published"], utc=True, errors="coerce")
    live = cands[pub >= now - pd.Timedelta(days=WINDOW_DAYS)].copy()
    todo = [r for r in live.to_dict("records")
            if r["id"] not in decisions
            or (use_llm and decisions[r["id"]].get("decided_by") != "claude")
            or (use_llm and decisions[r["id"]].get("decider_version", 0) < DECIDER_VERSION)]
    todo.sort(key=lambda r: r.get("published") or "", reverse=True)
    stats["new"] = len(todo)
    if use_llm and todo:   # nothing new: no model call at all
        kept = []
        for start in range(0, min(len(todo), MAX_NEW_PER_RUN), BATCH):
            batch = todo[start:start + BATCH]
            try:
                got, usage = ask_claude(batch, "screen")
                _add_usage(stats, usage)
            except Exception as e:  # keep rule decisions for this batch; Claude retries next run
                stats["errors"].append(f"screen {type(e).__name__}: {str(e)[:200]}")
                got = {}
            for c in batch:
                r = got.get(c["id"])
                if r is None:
                    if c["id"] not in decisions:
                        decisions[c["id"]] = {**rule_decision(c), "decided_at": now.isoformat()}
                        stats["by_rules"] += 1
                    continue
                d = {"relevance": max(0, min(3, int(r.get("relevance", 0)))),
                     "affects": [a for a in r.get("affects", []) if a in AFFECTS][:2],
                     "summary": "", "summary_problem": None,
                     "uncertain": bool(r.get("uncertain")) or c["source"] == "gdelt",
                     "claim": r.get("claim") or ("official" if c["source"] != "gdelt" else "rumor"),
                     "why": (r.get("why") or "")[:160], "decided_by": "claude", "model": SCREEN_MODEL,
                     "decider_version": DECIDER_VERSION, "decided_at": now.isoformat()}
                decisions[c["id"]] = d
                stats["by_claude"] += 1
                if d["relevance"] >= 2:
                    kept.append(c)
        # Only the items that can be published get a summary, written by the larger model.
        for start in range(0, len(kept), BATCH):
            batch = kept[start:start + BATCH]
            try:
                got, usage = ask_claude(batch, "write")
                _add_usage(stats, usage)
            except Exception as e:  # headline only until the next run
                stats["errors"].append(f"write {type(e).__name__}: {str(e)[:200]}")
                continue
            for c in batch:
                summary = ((got.get(c["id"]) or {}).get("summary") or "").strip()
                problem = check_summary(summary, _source_text(c), c.get("description") or "")
                if problem:
                    stats["summary_dropped"] += 1
                    summary = ""
                decisions[c["id"]].update(summary=summary, summary_problem=problem, summary_model=MODEL)
                stats["summaries"] += bool(summary)
    for c in todo:
        if c["id"] not in decisions:
            decisions[c["id"]] = {**rule_decision(c), "decided_at": now.isoformat()}
            stats["by_rules"] += 1
    return stats


MIN_PRESS_OUTLETS = 3


def _is_scheduling(c: dict) -> bool:
    """A notice of when results will come out. The earnings calendar carries the date; the results
    release itself is the news."""
    from .events import SCHEDULING
    return bool(SCHEDULING.search(c.get("title") or ""))


def publishable(c: dict, d: dict) -> bool:
    """Official items need relevance 2. Press stories need relevance 3, an attributable corporate or
    policy fact (never a rumour, an allegation about a person, or opinion), several outlets, and at
    least one established outlet among them."""
    if _is_scheduling(c):
        return False
    if c["source"] != "gdelt":
        return d["relevance"] >= 2
    meta = json.loads(c.get("meta") or "{}")
    return (d["relevance"] >= 3 and d.get("claim") == "reported_fact" and c.get("kind") == "press_cluster"
            and meta.get("outlets", 0) >= MIN_PRESS_OUTLETS and bool(meta.get("trusted_outlets")))


def review_items(cands: pd.DataFrame, decisions: dict, now: pd.Timestamp) -> list[dict]:
    """Relevant items that may not auto-publish (rumours, allegations, opinion, thin sourcing):
    for Kevin's review list in the briefing draft. Never published by the site."""
    out = []
    for c in ([] if cands.empty else cands.to_dict("records")):
        d = decisions.get(c["id"])
        if not d or d["relevance"] < 2 or publishable(c, d) or not c.get("published") or _is_scheduling(c):
            continue
        if pd.Timestamp(c["published"]) < now - pd.Timedelta(days=WINDOW_DAYS):
            continue
        meta = json.loads(c.get("meta") or "{}")
        reason = ("allegation about a person" if d.get("claim") == "allegation" else
                  "unconfirmed report" if d.get("claim") == "rumor" else
                  "opinion or analysis" if d.get("claim") == "opinion" else
                  f"only {meta.get('outlets', 1)} outlet(s)" if meta.get("outlets", 0) < MIN_PRESS_OUTLETS else
                  "no established outlet" if not meta.get("trusted_outlets") else "below the press bar (relevance 3)")
        out.append({"date": c["published"][:10], "headline": c["title"], "url": c["url"], "publisher": c["publisher"],
                    "relevance": d["relevance"], "claim": d.get("claim"), "why_held": reason,
                    "outlets": meta.get("outlets"), "countries": meta.get("countries")})
    return sorted(out, key=lambda r: r["date"], reverse=True)[:25]


def select(cands: pd.DataFrame, decisions: dict, now: pd.Timestamp) -> list[dict]:
    if cands.empty:
        return []
    rows = []
    for c in cands.to_dict("records"):
        d = decisions.get(c["id"])
        if not d or not c.get("published"):
            continue
        when = pd.Timestamp(c["published"])
        if when < now - pd.Timedelta(days=WINDOW_DAYS) or when > now + pd.Timedelta(days=1):
            continue
        press = c["source"] == "gdelt"
        if not publishable(c, d):
            continue
        rows.append({"id": c["id"], "date": when.date().isoformat(), "headline": c["title"], "url": c["url"],
                     "publisher": c["publisher"], "company": c.get("company"), "kind": c["kind"],
                     "summary": d.get("summary") or "", "affects": d.get("affects", []),
                     "affects_label": [AFFECTS[a] for a in d.get("affects", [])],
                     "relevance": d["relevance"], "uncertain": bool(d.get("uncertain")),
                     "press_report": press, "decided_by": d.get("decided_by"),
                     "outlets": json.loads(c.get("meta") or "{}").get("outlets") if press else None})
    # One event, one line: a company's own release beats its 8-K for the same event (same company, within a day).
    ir = [(r["company"], pd.Timestamp(r["date"])) for r in rows if r["kind"] == "press_release"]
    rows = [r for r in rows if not (r["kind"] == "filing" and any(
        co == r["company"] and abs((d - pd.Timestamp(r["date"])).days) <= 1 for co, d in ir))]
    # The same press story from several outlets: keep the first headline.
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r["date"], r["relevance"]), reverse=True):
        key = " ".join(WORD.findall(r["headline"].lower())[:8])
        if r["press_report"] and key in seen:
            continue
        seen.add(key)
        out.append(r)
    press = [r for r in out if r["press_report"]][:MAX_PRESS]
    out = [r for r in out if not r["press_report"] or r in press]
    return out[:MAX_ITEMS]


# ----------------------------------------------------------- calendar

def calendar(today: dt.date) -> list[dict]:
    p = _data_dir() / "raw_meta" / "earnings_dates.json"
    if not p.exists():
        return []
    ed = json.loads(p.read_text())
    hist, announced = ed.get("history", {}), ed.get("announced", [])
    out = []
    for tk in CALENDAR_ORDER:
        past = sorted({h["date"] for h in hist.get(tk, [])})
        urls = {h["date"]: h["url"] for h in hist.get(tk, [])}
        last = max((d for d in past if d <= today.isoformat()), default=None)
        row = {"ticker": tk, "company": COMPANIES[tk], "last_reported": last, "last_url": urls.get(last), "next": None}
        conf = sorted((a for a in announced if a["ticker"] == tk and a["date"] >= today.isoformat()
                       and (last is None or a["date"] > last)), key=lambda a: a["date"])
        if conf:
            a = conf[0]
            row["next"] = {"date": a["date"], "status": "confirmed", "url": a["url"], "headline": a.get("headline")}
        elif last:
            # Same week as a year earlier: companies keep a steady rhythm. Shown as an estimate.
            lastd = dt.date.fromisoformat(last)
            est = sorted(dt.date.fromisoformat(d) + dt.timedelta(days=364) for d in past)
            est = [d for d in est if d >= lastd + dt.timedelta(days=60) and d >= today - dt.timedelta(days=7)]
            if est:
                row["next"] = {"date": est[0].isoformat(), "status": "estimated" if est[0] >= today else "overdue",
                               "basis": "same week as a year earlier"}
        out.append(row)
    return out


# --------------------------------------------------------------- main

LAST_RUN: dict = {}   # this run's Claude usage, for meta.json


def run(now: pd.Timestamp | None = None) -> str:
    from . import llm_auth

    now = now or pd.Timestamp.now(tz="UTC")
    feeds = feed_status()
    dp = decisions_path()
    decisions = json.loads(dp.read_text()) if dp.exists() else {}
    cands = candidates()
    try:
        from . import events
        clusters = pd.DataFrame(events.press_clusters(now))
    except Exception as e:  # the official feeds still work without the press search
        print(f"news: press clusters unavailable: {type(e).__name__}: {e}")
        clusters = pd.DataFrame()
    if not clusters.empty:
        cands = pd.concat([cands, clusters], ignore_index=True)
    stats = decide(cands, decisions, bool(llm_auth.available()), now)
    LAST_RUN.clear()
    LAST_RUN.update(cost_usd=stats["cost_usd"], tokens=stats["tokens"], screened=stats["by_claude"],
                    summaries=stats["summaries"])
    # Forget decisions for items that have left the candidate store.
    ids = set(cands["id"]) if not cands.empty else set()
    decisions = {k: v for k, v in decisions.items() if k in ids}
    dp.write_text(json.dumps(decisions, indent=0, sort_keys=True))

    last_ok = pd.Timestamp(feeds["last_success_at"]) if feeds.get("last_success_at") else None
    if last_ok is not None and last_ok.tzinfo is None:
        last_ok = last_ok.tz_localize("UTC")
    stale = last_ok is None or now - last_ok > pd.Timedelta(hours=STALE_HOURS)
    items = [] if stale else select(cands, decisions, now)
    export.write("news", {
        "generated_at": now.isoformat(timespec="minutes"), "feeds_ok_at": last_ok.isoformat() if last_ok is not None else None,
        "stale": stale, "stale_after_hours": STALE_HOURS, "window_days": WINDOW_DAYS, "show": show_on_site(),
        "affects_labels": AFFECTS, "items": items,
        "run": {k: v for k, v in stats.items() if k != "errors"} | {"errors": stats["errors"][:3]},
    })
    rp = export.STATE / "news_review.json"
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"generated_at": now.isoformat(timespec="minutes"),
                              "items": review_items(cands, decisions, now)}, indent=1))
    export.write("earnings_calendar", {"generated_at": now.isoformat(timespec="minutes"), "rows": calendar(now.date())})
    status = (f"{len(items)} items ({stats['by_claude']} read by Claude, {stats['by_rules']} by rules this run, "
              f"${stats['cost_usd']:.4f})")
    return ("stale: " + status) if stale else status


def review_list() -> list[dict]:
    """Held items for the briefing draft's review list (Kevin decides; nothing here is published)."""
    p = export.STATE / "news_review.json"
    return json.loads(p.read_text()).get("items", []) if p.exists() else []


def briefing_context(month: str, now: pd.Timestamp | None = None) -> list[dict]:
    """Published news items dated in `month` (YYYY-MM), for the briefing as context only.

    Headlines and links, never numbers to quote: the briefing's figures come from verified data.
    """
    p = export.OUT / "news.json"
    if not p.exists():
        return []
    doc = json.loads(p.read_text())
    if doc.get("stale"):
        return []
    return [{k: r[k] for k in ("date", "headline", "publisher", "url", "affects", "uncertain", "press_report")}
            for r in doc.get("items", []) if r["date"].startswith(month)]


if __name__ == "__main__":
    print(run())
