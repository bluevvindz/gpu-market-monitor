"""The "What changed" recap on the home page: a short AI-written note, refreshed monthly and after earnings.

Kevin's design (Dec 5 2026): the site's headline conclusions are verdicts with approved wordings
(site/src/lib/verdicts.js); this note is the only AI-written commentary on the pages, and it can't
change or restate a verdict. It runs when the Steam survey moves to a new month (the briefing's
month) or when a new earnings release lands, and it publishes only if it clears the briefing's gates:
every number is a placeholder filled from the fact table (briefing.check: fact check, framing and
copy lint), no causal or verdict language, and the sceptic's independent second read. If any gate
fails, the last good recap stays up. Model calls count against the briefing's monthly spend ceiling.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from . import briefing, export, llm_auth

STATE_NAME = "recap_state.json"
MAX_ATTEMPTS = 3          # per trigger; after that the old recap stays until the next trigger
RETRY_AFTER_HOURS = 20
MAX_BULLETS = 4

# The note reports moves. These belong to the verdicts, which have approved wordings of their own.
VERDICT_WORDS = re.compile(r"\b(squeez\w*|explanation|explains?|proves?|proof|confirms?|evidence (?:shows|points)|"
                           r"leading cause|the reason|we (?:think|believe|expect))\b", re.I)

SYSTEM = """You write the short "What changed" note at the top of GPU Market Monitor's home page. The site tracks NVIDIA, AMD, Intel and Micron from public data (SEC filings, Valve's Steam survey, retail prices) and asks whether the AI build-out is reaching PC gamers.
The site's conclusions are not yours to write: they are fixed, reviewed sentences chosen by rules (VERDICTS, given for context only). Do not restate them, argue with them, or answer the site's question in any form.

Write 2 to 4 bullets. Each bullet is one plain sentence about one thing that changed in the data since PREVIOUS (the last note: its date and the values it cited), most important first. If PREVIOUS is null, report the latest month's main moves instead. If TRIGGER is "earnings", lead with the new earnings release facts (ids starting an_release_): reported revenue, its change on a year earlier, and the company's guidance for the next quarter.
Hard rules:
- Never type a number, percentage, price or amount. Wherever a number belongs write {{fact_id}} using an id from FACTS. Years, quarter labels like Q3 and dates like November 30 are allowed as text.
- Before a direction word (up, down, rose, fell) next to a placeholder, check the sign of that fact's value.
- Report what moved, never why. No causal links ("because", "due to", "driven by", "as a result"). No words about squeezes, explanations, proof or evidence.
- Name companies (NVIDIA, AMD, Intel, Micron), not tickers. Name the period each figure covers.
- A Steam share move under 0.2 percentage points is noise: leave it out.
- Plain short words. No em dashes. No hype, filler or advice. Nothing a reader could act on as investment advice.
- Leave out anything that did not change since PREVIOUS. If nothing meaningful changed, return fewer bullets.
Return only JSON: {"bullets": [2 to 4 short strings]}."""


# Left out of the recap: per-card street prices (Keepa terms: shown in charts, not republished in text),
# forecasts (the site publishes none), share prices and returns (not this site's subject), forward-looking
# items, and news or filings about people (the briefing has its own rules for those).
EXCLUDE = ("an_price_", "an_fc_", "an_ret_", "an_rel_", "an_watch_", "an_news_", "an_event_")


def recap_facts(facts: pd.DataFrame) -> pd.DataFrame:
    ids = facts["fact_id"].astype(str)
    metric = facts["metric"].astype(str) if "metric" in facts.columns else pd.Series("", index=facts.index)
    return facts[~ids.str.startswith(EXCLUDE) & ~metric.str.contains("return", case=False)]


def _state_path() -> Path:
    return export.STATE / STATE_NAME


def load_state() -> dict:
    p = _state_path()
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def release_keys(facts: pd.DataFrame) -> list[str]:
    """One key per earnings release in the fact table: company and quarter."""
    f = facts[facts["fact_id"].astype(str).str.match(r"^an_release_.*_filed$")]
    return sorted({f"{r.entity}|{r.period}" for r in f.itertuples()})


def trigger(facts: pd.DataFrame, month: str, state: dict) -> tuple[str | None, str | None]:
    """('monthly' | 'earnings' | None, key). Monthly when the survey month moves on; earnings on a new release."""
    new = sorted(set(release_keys(facts)) - set(state.get("releases", [])))
    if state.get("month") != month:
        return "monthly", f"month:{month}"
    if new and state.get("releases") is not None:
        return "earnings", "release:" + ",".join(new)
    return None, None


def verdict_labels() -> dict:
    """The verdicts the pages show now (from the last published state), for context only."""
    p = export.OUT / "verdicts.json"
    try:
        v = json.loads(p.read_text()).get("verdicts", {}) if p.exists() else {}
    except (OSError, ValueError):
        v = {}
    return {k: s.get("shown") for k, s in v.items()}


def recap_problems(draft: dict, facts: pd.DataFrame) -> list[str]:
    """The briefing's gates, plus the recap's own: short, and no verdict language."""
    bullets = draft.get("bullets") or []
    doc = {"title": "", "bullets": bullets, "body_md": ""}
    problems = [] if 1 <= len(bullets) <= MAX_BULLETS else [f"{len(bullets)} bullets (1 to {MAX_BULLETS} allowed)"]
    problems += briefing.check(doc, facts).problems
    for b in bullets:
        for m in VERDICT_WORDS.finditer(briefing.PLACEHOLDER.sub("", b)):
            problems.append(f"verdict language '{m.group(0)}': the recap reports moves only")
    return list(dict.fromkeys(problems))


def run(facts: pd.DataFrame, month: str, spent_usd: float, record_spend, sample: bool = False,
        now: pd.Timestamp | None = None, ask=None, critique=None) -> dict:
    """One pipeline run. ask/critique are injectable for tests."""
    now = now or pd.Timestamp.now(tz="UTC")
    facts = recap_facts(facts)
    state = load_state()
    kind, key = trigger(facts, month, state)
    status: dict = {"trigger": kind}
    if not kind:
        return {**status, "status": "up to date"}
    if sample:
        return {**status, "status": "skipped on sample data"}
    att = state.get("attempt", {})
    if att.get("key") == key:
        if att.get("n", 0) >= MAX_ATTEMPTS:
            return {**status, "status": f"held: {MAX_ATTEMPTS} attempts failed, last recap stays", "problems": att.get("problems", [])}
        if now - pd.Timestamp(att["at"]) < pd.Timedelta(hours=RETRY_AFTER_HOURS):
            return {**status, "status": "held: waiting to retry", "problems": att.get("problems", [])}
    if not llm_auth.available():
        return {**status, "status": "held: no model sign-in"}
    if spent_usd >= briefing.MONTHLY_BUDGET_USD:
        return {**status, "status": f"held: monthly model budget reached (${spent_usd:.2f})"}

    ask = ask or briefing._ask_claude
    critique = critique or briefing.critique_with_claude
    prev = (json.loads((export.OUT / "recap.json").read_text()) if (export.OUT / "recap.json").exists() else {})
    previous = {"date": prev.get("published_at"), "bullets": prev.get("bullets", [])} if prev else None
    payload = {"TRIGGER": kind, "month": month, "PREVIOUS": previous, "VERDICTS": verdict_labels(),
               "FACTS": briefing.facts_for_model(facts)}
    usage: dict = {}
    problems: list[str] = []
    doc = None
    try:
        draft, _, u = ask(SYSTEM, payload)
        usage["draft"] = u
        problems = recap_problems(draft, facts)
        if problems:  # one chance to fix what the checker found
            draft, _, u = ask(SYSTEM, {**payload, "REJECTED_DRAFT": draft, "CHECKER_PROBLEMS": problems,
                                       "TASK": "The checker rejected REJECTED_DRAFT. Return corrected JSON that fixes every problem."})
            usage["correction"] = u
            problems = recap_problems(draft, facts)
        if not problems:
            r = briefing.render({"title": "What changed", "bullets": draft["bullets"], "body_md": ""}, facts)
            c = critique({"title": r["title"], "bullets": r["bullets"], "body_md": ""}, facts, month)
            usage["skeptic"] = c.pop("_usage", {})
            blockers = [f"sceptic: {i.get('problem', '')} ({i.get('quote', '')})" for i in c.get("issues", []) if i.get("severity") == "blocker"]
            if c.get("verdict") == "unavailable":
                blockers.append("sceptic unavailable")
            problems = blockers
            if not blockers:
                doc = {"bullets": r["bullets"], "trigger": kind, "trigger_key": key, "month": month,
                       "published_at": now.isoformat(timespec="minutes"), "drafted_by": briefing.MODEL,
                       "cited_fact_ids": r["cited_fact_ids"],   # ids only: the values appear only as the page's text (Keepa terms)
                       "checks": {"numbers_verified": len(r["cited_fact_ids"]), "skeptic": {k: c.get(k) for k in ("verdict", "summary")}}}
    except Exception as e:  # malformed output or an API error is a failed attempt, never a crash
        problems = problems or [f"draft failed: {type(e).__name__}: {e}"]
    usage = {k: v for k, v in usage.items() if v}
    if usage:
        total = {k: round(sum(float(p.get(k, 0) or 0) for p in usage.values()), 4) for k in ("input_tokens", "output_tokens", "cost_usd")}
        record_spend(month, briefing.MODEL, total, {f"recap_{k}": v for k, v in usage.items()})
        status["usage"] = total
    export.STATE.mkdir(parents=True, exist_ok=True)
    if doc:
        export.write("recap", doc)
        new_state = {"month": month, "releases": release_keys(facts), "published_at": doc["published_at"]}
        _state_path().write_text(json.dumps(new_state, indent=1))
        return {**status, "status": "published", "bullets": len(doc["bullets"])}
    n = att.get("n", 0) + 1 if att.get("key") == key else 1
    _state_path().write_text(json.dumps({**state, "attempt": {"key": key, "n": n, "at": now.isoformat(timespec="minutes"), "problems": problems}}, indent=1, default=str))
    print(f"::warning title=Recap held::{'; '.join(problems)[:500]}")
    return {**status, "status": "held: failed checks, last recap stays", "problems": problems}
