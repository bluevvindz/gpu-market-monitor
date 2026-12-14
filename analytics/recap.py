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

from gmm.core import private_dir

from . import briefing, export, llm_auth

PROMPT_VERSION = 5        # part of the attempt key: a prompt change gets fresh attempts (4: sceptic revision; 5: quarter-end labels)
STATE_NAME = "recap_state.json"
MAX_CHARS = 240           # one plain sentence per bullet
MAX_ATTEMPTS = 3          # per trigger; after that the old recap stays until the next trigger
RETRY_AFTER_HOURS = 20
MAX_BULLETS = 4

# The note reports moves. These belong to the verdicts, which have approved wordings of their own.
VERDICT_WORDS = re.compile(r"\b(squeez\w*|explanation|explains?|proves?|proof|confirms?|evidence (?:shows|points)|"
                           r"leading cause|the reason|we (?:think|believe|expect)|suggest\w*|signs? of|signals?|"
                           r"reflect\w*|indicat\w*|points? to|amid|reach\w* (?:PC )?gamers|AI build-?out|"
                           r"consistent with|in line with|evidence|shows?|showing|means?|tied to|linked to|AI demand|spill\w*|"
                           r"driv\w*|fuel\w*|thanks to|on the back of)\b", re.I)
# The site publishes no forecasts. The only forward-looking figure allowed is a company's own guidance,
# placed by its an_release_*_guide_* placeholder in the same sentence.
FORECAST_WORDS = re.compile(r"\b(will|would|could|may|might|going to|likely|unlikely|expect\w*|on track|poised|"
                            r"set to|outlook|going forward|next (?:month|quarter|year)|coming (?:months?|quarters?)|"
                            r"upcoming|plans? to|forecast\w*|predict\w*|project\w*|should|guid\w*)\b", re.I)
# Words a company's own guidance may use; only these are waived, and only beside a guidance placeholder.
GUIDANCE_WORDS = re.compile(r"^(?:guid\w*|expect\w*|outlook|next quarter|forecast\w*|project\w*)$", re.I)
SINCE_LAST = re.compile(r"\b(?:since|than|from|compared with|versus|vs\.?)\s+(?:in\s+)?(?:our|the|this)?\s*"
                        r"(?:last|previous|prior|earlier)\s+(?:note|update|recap|edition|version)\b", re.I)
MOVE_WORDS = briefing.UP_WORDS | briefing.DOWN_WORDS | {
    "jumped", "jump", "higher", "lower", "climbing", "rising", "falling", "gains", "surged", "surge", "slid", "eased",
    "easing", "rebounded", "recovered", "widened", "narrowed", "grow", "growing", "shrinking", "dipped", "dip", "soared",
    "tumbled", "plunged", "increased", "decreased", "added", "shed"}
UP_MOVES = briefing.UP_WORDS | {"jumped", "jump", "higher", "climbing", "rising", "gains", "surged", "surge", "rebounded",
                                "recovered", "widened", "grow", "growing", "soared", "added"}
MOVE = re.compile(r"\b(" + "|".join(sorted(MOVE_WORDS)) + r")\b", re.I)
MONTHS = {"January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"}
# Only the four calendar quarters: "from October to November" (a Steam month) and other month windows stay allowed.
QUARTER_SPAN = re.compile(r"\b(?:January\s*(?:to|through|-|–)\s*March|April\s*(?:to|through|-|–)\s*June|"
                          r"July\s*(?:to|through|-|–)\s*September|October\s*(?:to|through|-|–)\s*December)\b", re.I)
GUIDE_FACT = re.compile(r"\{\{\s*an_release_\w+_guide_(?:low|high|mid)\s*\}\}")
CHANGE_FACT = re.compile(r"_(?:mom|yoy|qoq|change)$")
NOISE_PP = 0.2

SYSTEM = """You write the short "What changed" note at the top of GPU Market Monitor's home page. The site tracks NVIDIA, AMD, Intel and Micron from public data (SEC filings, Valve's Steam survey, retail prices) and asks whether the AI build-out is reaching PC gamers.
The site's conclusions are not yours to write: they are fixed, reviewed sentences chosen by rules (VERDICTS, given for context only). Do not restate them, argue with them, or answer the site's question in any form.

Write 2 to 4 bullets. Each bullet is one plain sentence about one thing that moved in the latest data, most important first. A move must be a change fact in FACTS (ids ending _mom, _yoy or _qoq, or a new earnings release), never your own comparison of two numbers. PREVIOUS is the last note, given only so you do not repeat it word for word. If TRIGGER is "earnings", lead with the new earnings release facts (ids starting an_release_): reported revenue, its change on a year earlier, and the company's guidance for the next quarter.
Hard rules:
- Never type a number, percentage, price or amount. Wherever a number belongs write {{fact_id}} using an id from FACTS. Years, quarter labels like Q3 and dates like November 30 are allowed as text.
- Before a direction word (up, down, rose, fell) next to a placeholder, check the sign of that fact's value.
- Report what moved, never why. No causal links ("because", "due to", "driven by", "as a result"). No words about squeezes, explanations, proof, evidence, signs, signals or what a figure suggests or reflects.
- Nothing about the future (will, may, likely, expect, outlook, next quarter) except a company's own guidance, given with its an_release_ guidance fact, in a bullet with no other forward-looking words.
- A word of movement (rose, fell, higher, jumped, eased) needs a change fact (id ending _mom, _yoy or _qoq) of the same sign in the same bullet. Never compare with the last note.
- Name companies (NVIDIA, AMD, Intel, Micron), not tickers. Name the period each figure covers. For segment revenue (an_rev_*), name the period only with its {{an_rev_..._quarter}} fact (company fiscal quarters don't match calendar months), never as months like "July to September".
- A Steam share move under 0.2 percentage points is noise: leave it out.
- Plain short words. No em dashes. No hype, filler or advice. Nothing a reader could act on as investment advice.
- If little moved, return fewer bullets. Each bullet at most 220 characters.
Return only JSON: {"bullets": [2 to 4 short strings]}."""


# Left out of the recap: per-card street prices (Keepa terms: shown in charts, not republished in text),
# forecasts (the site publishes none), share prices and returns (not this site's subject), forward-looking
# items, and news or filings about people (the briefing has its own rules for those).
# The squeeze test (an_squeeze_*) belongs to the squeeze verdict, not to a note about moves.
EXCLUDE = ("an_price_", "an_fc_", "an_ret_", "an_rel_", "an_watch_", "an_news_", "an_event_", "an_squeeze_")


def recap_facts(facts: pd.DataFrame) -> pd.DataFrame:
    ids = facts["fact_id"].astype(str)
    metric = facts["metric"].astype(str) if "metric" in facts.columns else pd.Series("", index=facts.index)
    return facts[~ids.str.startswith(EXCLUDE) & ~metric.str.contains("return", case=False)
                 & ~metric.isin(briefing.CARD_PRICE_METRICS)]   # single-card prices never reach the note


def _state_path() -> Path:
    """Private (Actions cache), never the public data branch: held drafts and checker messages quote values."""
    return private_dir() / "analytics" / STATE_NAME


def load_state() -> dict:
    p = _state_path()
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def release_keys(facts: pd.DataFrame, seen: list[str] | tuple = ()) -> list[str]:
    """One key per company and quarter of reported results: a press release (an_release_*_filed) or,
    for a company whose release is not ingested, the latest quarter in its filed segment revenue (an_rev_*)."""
    ids = facts["fact_id"].astype(str)
    keys = {f"{r.entity}|{str(r.period)[:10]}" for r in facts[ids.str.match(r"^an_release_.*_filed$")].itertuples()}
    rev = facts[ids.str.startswith("an_rev_")]
    rel = {}
    for k in keys | {k for k in seen if "|q:" not in k}:   # a release seen before still covers its 10-Q
        t, d = k.split("|")
        rel.setdefault(t, []).append(pd.Timestamp(d))
    for ticker, g in rev.groupby(rev["entity"].astype(str).str.split().str[0]):
        q = pd.Timestamp(str(g["period"].astype(str).max())[:10])
        # A press release for the same quarter (fiscal ends up to a few months after the calendar quarter start)
        # already triggered: the 10-Q that follows it is not a second earnings event.
        if any(pd.Timedelta(0) <= d - q <= pd.Timedelta(days=150) for d in rel.get(ticker, [])):
            continue
        keys.add(f"{ticker}|q:{q.date()}")
    return sorted(keys)


def _exhausted(state: dict, key: str) -> bool:
    return state.get("attempts", {}).get(key, {}).get("n", 0) >= MAX_ATTEMPTS


# Checked on the text as the page shows it, with every placeholder filled: a unit the model typed again
# after a placeholder that already carries it ("0.5 percentage points points"), or any doubled word.
DOUBLED = re.compile(r"\b(\w+)\s+\1\b|percentage points?\s+(?:points?|pp)\b|%\s*(?:percent|per cent)\b|\bpp\s+points?\b", re.I)


def rendered_problems(bullets: list[str]) -> list[str]:
    return ([f"doubled word or unit in the text as shown: '{m.group(0)}'" for b in bullets for m in DOUBLED.finditer(b)]
            + [f"a period named as calendar months: '{m.group(0)}'" for b in bullets for m in QUARTER_SPAN.finditer(b)])


def shown_bullets() -> list[str]:
    """The note on the page now, if any."""
    try:
        prev = json.loads((export.OUT / "recap.json").read_text()) if (export.OUT / "recap.json").exists() else {}
    except (OSError, ValueError):
        return []
    b = prev.get("bullets") if isinstance(prev, dict) else None
    return [x for x in b if isinstance(x, str)] if isinstance(b, list) else []


def withdrawn_facts(doc: dict, facts: pd.DataFrame) -> set[str]:
    """Fact ids the shown note cites that the data no longer has, or now has as blank: a figure withdrawn
    as a measurement error (Intel's like-for-like card share after the Dec 2026 Steam name fix) must not
    stay on the home page while the page it comes from says it isn't measured."""
    cited = set(doc.get("cited_fact_ids") or []) if isinstance(doc, dict) else set()
    if not cited:
        return set()
    vals = facts.drop_duplicates("fact_id", keep="last").set_index("fact_id")["value"] if len(facts) else pd.Series(dtype=object)
    return {c for c in cited if c not in vals.index or pd.isna(vals.loc[c]) or str(vals.loc[c]).strip() == ""}


def withdraw(doc: dict, gone: set[str], now: pd.Timestamp) -> dict:
    """Take the bullets that cite a withdrawn figure off the page now, before any redraft. A note written
    before per-bullet ids were kept can't be split, so it comes down whole; the page then shows no note."""
    per = doc.get("bullet_fact_ids")
    bullets = doc.get("bullets") or []
    if isinstance(per, list) and len(per) == len(bullets):
        keep = [i for i, ids in enumerate(per) if not set(ids or []) & gone]
    else:
        keep = []
    out = {**doc, "bullets": [bullets[i] for i in keep],
           "cited_fact_ids": sorted({c for i in keep for c in (per[i] or [])}) if keep else [],
           "withdrawn": {"at": now.isoformat(timespec="minutes"), "bullets": len(bullets) - len(keep),
                         "reason": "a figure it cited is no longer in the data"}}
    if isinstance(per, list) and keep:
        out["bullet_fact_ids"] = [per[i] for i in keep]
    else:
        out.pop("bullet_fact_ids", None)
    export.write("recap", out)
    return out


def withdraw_stale(facts: pd.DataFrame, now: pd.Timestamp | None = None) -> dict:
    """Run on every non-sample run, before the verification and overdue gates, so a withdrawn figure never
    waits on a redraft to come off the page. Facts are filtered as the recap sees them: a figure the recap
    may no longer quote (a new EXCLUDE prefix) also comes down, deliberately."""
    try:
        shown = json.loads((export.OUT / "recap.json").read_text()) if (export.OUT / "recap.json").exists() else {}
    except (OSError, ValueError):
        return {}
    shown = shown if isinstance(shown, dict) else {}
    gone = withdrawn_facts(shown, recap_facts(facts))
    return withdraw(shown, gone, now or pd.Timestamp.now(tz="UTC")) if gone else shown


def trigger(facts: pd.DataFrame, month: str, state: dict) -> tuple[str | None, str | None]:
    """('monthly' | 'earnings' | None, key). Monthly when the survey month moves on; earnings on a new release.
    Attempts are counted per key, so a month whose attempts are used up does not block a new release."""
    new = sorted(set(release_keys(facts, state.get("releases", []))) - set(state.get("releases", [])))
    cands = []
    if state.get("month") != month:
        cands.append(("monthly", f"v{PROMPT_VERSION}|month:{month}"))
    if new and (state.get("releases") is not None or state.get("month") != month):
        cands.append(("earnings", f"v{PROMPT_VERSION}|release:" + ",".join(new)))
    if not cands:
        return None, None
    return next((c for c in cands if not _exhausted(state, c[1])), cands[0])


def verdict_labels() -> dict:
    """The verdicts the pages show now (from the last published state), for context only."""
    p = export.OUT / "verdicts.json"
    try:
        v = json.loads(p.read_text()).get("verdicts", {}) if p.exists() else {}
    except (OSError, ValueError):
        v = {}
    return {k: s.get("shown") for k, s in v.items()}


SCEPTIC_ADDENDUM = """
This text is the short "What changed" note on the home page, not a full briefing: judge it as 1 to 4 bullets that should report moves only.
SITE_CONCLUSIONS are the site's fixed conclusions. Mark a blocker if the note restates, answers, hints at or argues with any of them, gives a cause for a move, or says anything about the future other than a company's own guidance."""


def sceptic(doc: dict, facts: pd.DataFrame, month: str) -> dict:
    """The briefing's sceptic, told what a recap is and which conclusions it must not restate. Adds `_usage`."""
    payload = {"month": month, "BRIEFING": {k: doc[k] for k in ("title", "bullets", "body_md")},
               "SITE_CONCLUSIONS": verdict_labels(), "FACTS": briefing.facts_for_model(facts)}
    out, _, usage = briefing._ask_claude(briefing.SKEPTIC + SCEPTIC_ADDENDUM, payload)
    issues = [i for i in out.get("issues", []) if isinstance(i, dict)]
    return {"verdict": "revise" if any(i.get("severity") == "blocker" for i in issues) else out.get("verdict", "pass"),
            "issues": issues, "_usage": usage}


def recap_problems(draft: dict, facts: pd.DataFrame, people: set[str] | frozenset = frozenset()) -> list[str]:
    """The briefing's gates, plus the recap's own: short, no verdicts, no forecasts, moves backed by change facts.
    people: names from the full fact table's approved event sentences (excluded here), which may not be typed."""
    bullets = draft.get("bullets") if isinstance(draft, dict) else None
    if not isinstance(bullets, list) or not all(isinstance(b, str) and b.strip() for b in bullets):
        return ["bullets must be a list of non-empty strings"]
    problems = [] if 1 <= len(bullets) <= MAX_BULLETS else [f"{len(bullets)} bullets (1 to {MAX_BULLETS} allowed)"]
    problems += briefing.check({"title": "", "bullets": bullets, "body_md": ""}, facts).problems
    if not problems:
        try:
            problems += rendered_problems(briefing.render({"title": "", "bullets": bullets, "body_md": ""}, facts)["bullets"])
        except Exception as e:  # noqa: BLE001
            problems.append(f"could not render: {type(e).__name__}")
    by_id = facts.drop_duplicates("fact_id").set_index("fact_id")
    for b in bullets:
        typed = briefing.PLACEHOLDER.sub("", b)
        if len(b) > MAX_CHARS:
            problems.append(f"a bullet is {len(b)} characters (at most {MAX_CHARS})")
        for m in VERDICT_WORDS.finditer(typed):
            problems.append(f"verdict language '{m.group(0)}': the recap reports moves only")
        for m in FORECAST_WORDS.finditer(typed):
            if not (GUIDE_FACT.search(b) and GUIDANCE_WORDS.match(m.group(0))):
                problems.append(f"forward-looking word '{m.group(0)}': the site publishes no forecasts")
        if SINCE_LAST.search(typed):
            problems.append("compares with the last note: report change facts from the data instead")
        for person in sorted(people):
            if re.search(rf"\b{re.escape(person)}\b", typed):
                problems.append(f"'{person}' typed: the recap does not report on people")
        cited = briefing.PLACEHOLDER.findall(b)
        for c in cited:   # segment revenue names its period by the company's own quarter end, never calendar months
            m = re.fullmatch(r"(an_rev_\w+?)(?:_yoy)?", c)
            if m and not c.endswith("_quarter") and f"{m.group(1)}_quarter" in by_id.index and f"{m.group(1)}_quarter" not in cited:
                problems.append(f"{c} needs its period from {{{{{m.group(1)}_quarter}}}} in the same bullet")
        for m in MOVE.finditer(typed):   # a word of movement needs a change fact of the same sign beside it
            sign = 1 if m.group(1).lower() in UP_MOVES else -1
            ok = [c for c in cited if CHANGE_FACT.search(c) and c in by_id.index
                  and pd.notna(pd.to_numeric(by_id.loc[c, "value"], errors="coerce"))
                  and float(by_id.loc[c, "value"]) * sign > 0]
            if not ok:
                problems.append(f"'{m.group(1)}' claims a move with no change fact of that sign in the bullet")
        for c in cited:   # Steam's sampling noise: monthly share moves under 0.2 pp are not news
            if c.endswith("_mom") and c in by_id.index and str(by_id.loc[c].get("unit", "")) == "pp":
                v = pd.to_numeric(by_id.loc[c, "value"], errors="coerce")
                if pd.notna(v) and abs(float(v)) < NOISE_PP:
                    problems.append(f"{c} is under {NOISE_PP} percentage points, inside Steam's sampling noise")
    return list(dict.fromkeys(problems))


def redact(problem: str) -> str:
    """A checker message for public logs: no quoted text, no values."""
    p = re.sub(r"(['\"]).*?\1", "[text]", problem)
    p = re.sub(r"\(.*?\)", "", p)
    return re.sub(r"-?\d[\d.,]*", "#", p).strip()


def run(facts: pd.DataFrame, month: str, spent_usd: float, record_spend, sample: bool = False,
        now: pd.Timestamp | None = None, ask=None, critique=None) -> dict:
    """One pipeline run. ask/critique are injectable for tests."""
    now = now or pd.Timestamp.now(tz="UTC")
    facts_all = facts
    facts = recap_facts(facts)
    vocab = set(re.findall(r"[A-Za-z]+", " ".join(facts[c].astype(str).str.cat(sep=" ") for c in ("entity", "metric") if c in facts.columns)))
    people = {w for w in briefing.protected_names(facts_all) if w not in MONTHS and w not in vocab}
    state = load_state()
    kind, key = trigger(facts, month, state)
    try:
        shown = json.loads((export.OUT / "recap.json").read_text()) if (export.OUT / "recap.json").exists() else {}
    except (OSError, ValueError):
        shown = {}
    shown = shown if isinstance(shown, dict) else {}
    gone = withdrawn_facts(shown, facts)   # deliberate: a cited id the recap may no longer quote counts as gone
    if gone and not sample:
        shown = withdraw(shown, gone, now)
    if not kind and (gone or shown.get("withdrawn") or rendered_problems(shown_bullets())):
        # The note on the page fails a check added since, or lost a figure: redo it.
        kind, key = "monthly", f"v{PROMPT_VERSION}|repair:{month}" + (":withdrawn" if (gone or shown.get("withdrawn")) else "")
    status: dict = {"trigger": kind}
    if not kind:
        return {**status, "status": "up to date"}
    if sample:
        return {**status, "status": "skipped on sample data"}
    att = state.get("attempts", {}).get(key, {})
    if att:
        if att.get("n", 0) >= MAX_ATTEMPTS:
            return {**status, "status": f"held: {MAX_ATTEMPTS} attempts failed, last recap stays", "problems": att.get("public", [])}
        if now - pd.Timestamp(att["at"]) < pd.Timedelta(hours=RETRY_AFTER_HOURS):
            return {**status, "status": "held: waiting to retry", "problems": att.get("public", [])}
    if not llm_auth.available():
        return {**status, "status": "held: no model sign-in"}
    if spent_usd >= briefing.MONTHLY_BUDGET_USD:
        return {**status, "status": f"held: monthly model budget reached (${spent_usd:.2f})"}

    ask = ask or briefing._ask_claude
    critique = critique or sceptic
    try:
        prev = json.loads((export.OUT / "recap.json").read_text()) if (export.OUT / "recap.json").exists() else {}
    except (OSError, ValueError):
        prev = {}
    prev = prev if isinstance(prev, dict) else {}
    previous = {"date": prev.get("published_at"), "bullets": prev.get("bullets", [])} if prev.get("bullets") else None
    payload = {"TRIGGER": kind, "month": month, "PREVIOUS": previous, "VERDICTS": verdict_labels(),
               "FACTS": briefing.facts_for_model(facts)}
    usage: dict = {}
    problems: list[str] = []
    doc = None
    try:
        draft, _, u = ask(SYSTEM, payload)
        usage["draft"] = u
        problems = recap_problems(draft, facts, people)
        if problems:  # one chance to fix what the checker found
            draft, _, u = ask(SYSTEM, {**payload, "REJECTED_DRAFT": draft, "CHECKER_PROBLEMS": problems,
                                       "TASK": "The checker rejected REJECTED_DRAFT. Return corrected JSON that fixes every problem."})
            usage["correction"] = u
            problems = recap_problems(draft, facts, people)
        if not problems:
            r = briefing.render({"title": "What changed", "bullets": draft["bullets"], "body_md": ""}, facts)
            try:
                c = critique({"title": r["title"], "bullets": r["bullets"], "body_md": ""}, facts, month)
            except Exception as e:  # noqa: BLE001
                c = {"verdict": "unavailable", "issues": [], "_usage": getattr(e, "usage", None) or {}, "_error": f"{type(e).__name__}"}
            usage["skeptic"] = c.pop("_usage", {})
            blockers = [f"sceptic: {i.get('problem', '')} ({i.get('quote', '')})" for i in c.get("issues", []) if i.get("severity") == "blocker"]
            if c.get("verdict") == "unavailable":
                blockers.append("sceptic unavailable " + c.get("_error", ""))
            if blockers and c.get("verdict") != "unavailable":
                # One revision with the sceptic's objections (sent to the model only; never logged), then
                # every check again and a fresh sceptic read. Before this, a blocker ended the attempt, and
                # three attempts in a row could fail on fixable wording while a stale note stayed up.
                draft, _, u = ask(SYSTEM, {**payload, "REJECTED_DRAFT": draft, "SCEPTIC_PROBLEMS": blockers,
                                           "TASK": "An independent reviewer rejected REJECTED_DRAFT for SCEPTIC_PROBLEMS. "
                                                   "Return corrected JSON that fixes every problem, or drops the bullet it is about."})
                usage["revision"] = u
                problems = recap_problems(draft, facts, people)
                if problems:
                    raise ValueError("revision failed the checks")
                r = briefing.render({"title": "What changed", "bullets": draft["bullets"], "body_md": ""}, facts)
                try:
                    c = critique({"title": r["title"], "bullets": r["bullets"], "body_md": ""}, facts, month)
                except Exception as e:  # noqa: BLE001
                    c = {"verdict": "unavailable", "issues": [], "_usage": getattr(e, "usage", None) or {}, "_error": f"{type(e).__name__}"}
                usage["skeptic_2"] = c.pop("_usage", {})
                blockers = [f"sceptic: {i.get('problem', '')} ({i.get('quote', '')})" for i in c.get("issues", []) if i.get("severity") == "blocker"]
                if c.get("verdict") == "unavailable":
                    blockers.append("sceptic unavailable " + c.get("_error", ""))
            problems = blockers
            if not blockers:
                doc = {"bullets": r["bullets"], "trigger": kind, "trigger_key": key, "month": month,
                       "published_at": now.isoformat(timespec="minutes"), "drafted_by": briefing.MODEL,
                       # ids only: the values appear only as the page's text (Keepa terms)
                       "cited_fact_ids": r["cited_fact_ids"],
                       "bullet_fact_ids": [list(dict.fromkeys(briefing.PLACEHOLDER.findall(b))) for b in draft["bullets"]],
                       "checks": {"numbers_filled_from_data": len(r["cited_fact_ids"]), "skeptic": c.get("verdict")}}
    except Exception as e:  # malformed output or an API error is a failed attempt, never a crash
        if getattr(e, "usage", None):   # briefing.BilledFailure: the call was billed, so it counts against the ceiling
            usage[f"failed_{len(usage)}"] = e.usage
        problems = problems or [f"draft failed: {type(e).__name__}"]
    usage = {k: v for k, v in usage.items() if v}
    if usage:
        total = {k: round(sum(float(p.get(k, 0) or 0) for p in usage.values()), 4) for k in ("input_tokens", "output_tokens", "cost_usd")}
        record_spend(month, briefing.MODEL, total, {f"recap_{k}": v for k, v in usage.items()})
        status["usage"] = total
    _state_path().parent.mkdir(parents=True, exist_ok=True)
    if doc:
        export.write("recap", doc)
        seen = state.get("releases", [])
        new_state = {"month": month, "releases": sorted(set(seen) | set(release_keys(facts, seen)))[-200:],
                     "published_at": doc["published_at"]}
        _state_path().write_text(json.dumps(new_state, indent=1))
        return {**status, "status": "published", "bullets": len(doc["bullets"])}
    n = att.get("n", 0) + 1
    # meta.json and the log are public: the sceptic's free text never goes there, checker messages are redacted.
    public = list(dict.fromkeys("sceptic blocker" if x.startswith("sceptic:") else redact(x) for x in problems))
    attempts = {k: v for k, v in state.get("attempts", {}).items() if k.startswith(f"v{PROMPT_VERSION}|")}
    attempts[key] = {"n": n, "at": now.isoformat(timespec="minutes"), "problems": problems, "public": public}
    _state_path().write_text(json.dumps({**{k: v for k, v in state.items() if k != "attempt"}, "attempts": attempts},
                                        indent=1, default=str))
    print(f"::warning title=Recap held::{'; '.join(public)[:500]}")
    return {**status, "status": "held: failed checks, last recap stays", "problems": public}
