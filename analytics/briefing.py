"""Phase 3: monthly AI briefing, grounded in computed facts and checked by code before it publishes.

Flow: facts table -> anomaly flags -> LLM draft -> checker -> publish or hold.

Grounding rule: the model never types a number. It writes {{fact_id}} placeholders, and code
fills them with the exact formatted value. The checker then rejects the draft if it cites an
unknown fact, or if any digit appears in the prose outside a placeholder (other than years and
quarter labels). So a published briefing cannot contain a number the data doesn't support.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL

MODEL = os.getenv("GMM_BRIEFING_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("GMM_BRIEFING_EFFORT", "medium")
PRICE_PER_MTOK = {"claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0), "claude-haiku-5-5": (0.10, 0.50)}  # USD in, out
from analytics.prices import STALE_DAYS as PRICE_STALE_DAYS, SUSPECT_ABOVE_MSRP_PCT as PRICE_SUSPECT_ABOVE_MSRP_PCT, listing_quality  # noqa: E402,F401
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")
UP_WORDS = {"up", "rose", "gained", "grew", "increased", "climbed", "gain", "rise", "increase"}
DOWN_WORDS = {"down", "fell", "lost", "dropped", "declined", "slipped", "shrank", "drop", "decline", "fall", "loss", "decrease", "slide"}
# "fell to {{x}}" names a level, not a change: the word says nothing about the sign of x, so it is not matched.
DIRECTION = re.compile(r"\b(" + "|".join(sorted(UP_WORDS | DOWN_WORDS)) + r")\b(?:\s+(?!(?:to|from|at)\b)\w+){0,2}?\s+\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}", re.I)
# "a {{x}} decline": the direction word can also follow the number.
DOWN_AFTER = re.compile(r"(\{\{\s*[A-Za-z0-9_.\-]+\s*\}\})(?=(?:\s+\w+)?\s+(?:decline|drop|fall|loss|decrease|slide)\b)", re.I)
# The briefing reports what moved, not why: none of its sources can establish a cause.
CAUSAL = re.compile(r"\b(because|due to|driven by|thanks to|as a result|shows? up (?:at|in)|led to|caused by|fuel(?:ed|ing|s)?|on the back of)\b", re.I)
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
# Years, quarter labels and calendar dates ("November 30") are not market numbers.
ALLOWED_NUMBERS = re.compile(rf"\b(?:19|20)\d{{2}}\b|\bQ[1-4]\b|S&P 500|\b(?:8|10|6|20)-[KQF]\b|\b(?:{MONTHS}) \d{{1,2}}(?:st|nd|rd|th)?\b")
DRAFTER_VERSION = 21          # bump when the prompt or checker changes: held months are then redrafted at once
# "draft": briefings are written, checked and saved for review but not shown on the site.
# "auto": they publish on their own once the fact checker and the sceptic pass both clear them.
MODE = os.getenv("GMM_BRIEFING_MODE") or "draft"
# A single card's Keepa price is display material for the prices page (gmm/licensing.py). Briefing drafts, held
# drafts and published briefings are files on the public data branch, so the briefing quotes no single card:
# basket and vendor medians only. Turning this on needs those files moved to the private dir first.
QUOTE_CARD_PRICES = False
CARD_PRICE_METRICS = {"gpu_price", "gpu_price_vs_msrp", "gpu_price_30d_change"}
MONTHLY_BUDGET_USD = float(os.getenv("GMM_BRIEFING_MONTHLY_BUDGET_USD") or "5")  # model calls stop for the month past this
MAX_AI_ATTEMPTS = 3          # per month; after that the template version publishes
RETRY_AFTER_HOURS = 20       # the pipeline runs every 3 hours; don't pay for a redraft each time


# ---------- facts ----------

def _fact(fid, metric, entity, period, value, unit, source):
    return dict(fact_id=fid, metric=metric, entity=entity, period=str(period), value=value if value is None or isinstance(value, str) else float(value),
                unit=unit, source=source)


def build_facts(share: pd.DataFrame, prices_current: pd.DataFrame | None, squeeze_stats: dict | None,
                forecasts: pd.DataFrame | None, seg: pd.DataFrame) -> pd.DataFrame:
    rows = []
    share = share.copy()
    share["month"] = pd.to_datetime(share["month"])
    m = share["month"].max()
    for _, r in share[share["month"] == m].iterrows():
        v = r["vendor"].lower()
        rows += [_fact(f"an_share_{v}", "steam_gpu_share", r["vendor"], m.date(), r["share_pct"], "pct", "steam_survey"),
                 _fact(f"an_share_{v}_mom", "steam_gpu_share_mom_change", r["vendor"], m.date(), r["mom_change_pp"], "pp", "steam_survey"),
                 _fact(f"an_share_{v}_yoy", "steam_gpu_share_yoy_change", r["vendor"], m.date(), r["yoy_change_pp"], "pp", "steam_survey")]
        # The measure the share page leads with: each vendor's share of the graphics cards Steam names.
        # Across Valve's May 2026 relabel the yearly change counts only cards listed under the same name
        # at both ends (like for like); the all-GPU yearly change across it is not comparable and is withheld.
        if "discrete_share_of_identified_pct" in share.columns and pd.notna(r.get("discrete_share_of_identified_pct")):
            lfl = r.get("discrete_yoy_basis") == "like_for_like"
            rows += [_fact(f"an_cards_{v}", "steam_share_of_graphics_cards", r["vendor"], m.date(), r["discrete_share_of_identified_pct"], "pct", "steam_survey"),
                     _fact(f"an_cards_{v}_mom", "steam_share_of_graphics_cards_mom_change", r["vendor"], m.date(), r.get("discrete_mom_change_pp"), "pp", "steam_survey"),
                     _fact(f"an_cards_{v}_yoy", "steam_share_of_graphics_cards_yoy_change" + ("_like_for_like" if lfl else ""),
                           r["vendor"], m.date(), r.get("discrete_yoy_change_pp"), "pp", "steam_survey")]
    if prices_current is not None and len(prices_current):
        # A price far from MSRP or not refreshed lately is more often a bad or stale listing than a market
        # price: such cards are counted, not quoted.
        pc = prices_current if "quality" in prices_current.columns else listing_quality(prices_current)
        suspect = pc["quality"] != "ok"   # the same flag the prices page uses
        for _, p in pc[~suspect].iterrows():
            variant = str(p["variant"]).strip() if "variant" in pc.columns and pd.notna(p.get("variant")) else ""
            name = f"{p['gpu_model']} {variant}".strip()  # 8 GB and 16 GB versions are different products
            k = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            rows += [_fact(f"an_price_{k}", "gpu_price", name, p["price_date"], p["price_usd"], "usd", "keepa"),
                     _fact(f"an_price_{k}_vs_msrp", "gpu_price_vs_msrp", name, p["price_date"], p["pct_vs_msrp"], "pct", "keepa"),
                     _fact(f"an_price_{k}_30d", "gpu_price_30d_change", name, p["price_date"], p["change_30d_pct"], "pct", "keepa")]
        rows.append(_fact("an_price_unquoted_count", "gpus_left_out_as_suspect_or_stale", "all", pc["price_date"].max(),
                          int(suspect.sum()), "count", "keepa"))
        rows.append(_fact("an_price_tracked_count", "gpus_tracked", "all", prices_current["price_date"].max(),
                          len(prices_current), "count", "keepa"))
    seg = seg.copy()
    seg["calendar_quarter"] = pd.to_datetime(seg["calendar_quarter"])
    for (tk, s), g in seg.groupby(["ticker", "segment"]):
        last = g.sort_values("calendar_quarter").iloc[-1]
        k = re.sub(r"[^a-z0-9]+", "_", f"{tk}_{s}".lower())
        rows += [_fact(f"an_rev_{k}", "segment_revenue", f"{tk} {s}", last["calendar_quarter"].date(), last["revenue"], "usd", "sec_edgar"),
                 _fact(f"an_rev_{k}_yoy", "segment_revenue_yoy", f"{tk} {s}", last["calendar_quarter"].date(),
                       None if pd.isna(last["revenue_yoy"]) else last["revenue_yoy"] * 100, "pct", "sec_edgar")]
        # The company's own quarter end, as words, so text never names the calendar bucket instead: NVIDIA's
        # quarter bucketed 2026-07-01 ran from July 27 to October 25, not "July to September".
        if "period_end" in g.columns and pd.notna(last.get("period_end")):
            pe = pd.Timestamp(last["period_end"])
            rows.append(_fact(f"an_rev_{k}_quarter", "segment_revenue_quarter_label", f"{tk} {s}", last["calendar_quarter"].date(),
                              f"the quarter ended {pe:%B} {pe.day}, {pe.year}", "label", "sec_edgar"))
    # The site no longer publishes its own revenue forecasts, so none reaches the briefing (`forecasts` is unused).
    if squeeze_stats and squeeze_stats.get("correlation") is not None:
        what = ("correlation between quarter-over-quarter changes in NVIDIA's data-center share of revenue and in the gaming-card premium "
                "(the site's earlier test" + ("" if squeeze_stats.get("conclusive") else
                                            "; no detectable link, and the result depends on one quarter" if squeeze_stats.get("robust") is False
                                            else "; no detectable link") + ")")
        rows.append(_fact("an_squeeze_corr", "squeeze_correlation", what, m.date(), squeeze_stats["correlation"], "corr", "analytics"))
        # The sample is the number of quarter-over-quarter changes, not the months of prices behind them.
        rows.append(_fact("an_squeeze_changes", "squeeze_quarterly_changes_in_sample", "NVIDIA", m.date(),
                          squeeze_stats.get("n", squeeze_stats.get("n_months")), "count", "analytics"))
    df = pd.DataFrame(rows)
    return df[df["value"].notna()].reset_index(drop=True)


def format_fact(f: dict, absolute: bool = False) -> str:
    """`absolute` drops the sign, for a value that follows a direction word ("fell 8.1%")."""
    v, u = f["value"], f["unit"]
    if not isinstance(v, (int, float, np.integer, np.floating)):
        return str(v)  # labels such as "FY2026 Q3"
    if absolute and u in ("pct", "ratio"):
        v = abs(v)
    if u == "ratio":  # 0.26 means 26%
        return f"{v * 100:.1f}%"
    if u == "usd" and abs(v) < 1000:
        return f"${v:,.2f}"
    if u == "usd":
        if abs(v) >= 1e9:
            return f"${v / 1e9:.1f} billion"
        if abs(v) >= 1e6:
            return f"${v / 1e6:.0f} million"
        return f"${v:,.0f}"
    if u == "pct":
        return f"{v:.1f}%"
    if u == "ntd_m":  # TSMC reports in millions of New Taiwan dollars
        return f"NT${v / 1e3:,.1f} billion"
    if u == "multiple":  # 3.1 means the level is 3.1 times its starting point
        return f"{v:.1f} times"
    if u == "pp":
        return f"{abs(v):.1f} percentage points"
    if u == "count":
        return f"{int(v)}"
    return f"{v:.2f}"


# ---------- anomalies ----------

def robust_z(x: pd.Series) -> pd.Series:
    med = x.median()
    mad = (x - med).abs().median() * 1.4826
    return (x - med) / (mad if mad > 0 else np.nan)


def detect_anomalies(share: pd.DataFrame, prices_current: pd.DataFrame | None, forecast_log_vs_actual: pd.DataFrame | None,
                     z: float = 3.0) -> list[dict]:
    out = []
    share = share.copy()
    share["month"] = pd.to_datetime(share["month"])
    for v, g in share.groupby("vendor"):
        s = g.set_index("month")["share_pct"].asfreq("MS").interpolate()
        if len(s) < 36:
            continue
        resid = pd.Series(STL(s, period=12, robust=True).fit().resid, index=s.index)
        rz = robust_z(resid)
        if abs(rz.iloc[-1]) >= z:
            out.append(dict(kind="share_shift", entity=v, period=str(s.index[-1].date()), score=round(float(rz.iloc[-1]), 1),
                            fact_ids=[f"an_share_{v.lower()}", f"an_share_{v.lower()}_mom"]))
    if prices_current is not None and "quality" in prices_current.columns:
        prices_current = prices_current[prices_current["quality"] == "ok"]   # a junk listing's jump is not a price move
    if prices_current is not None and len(prices_current) >= 5:
        rz = robust_z(prices_current["change_30d_pct"].astype(float))
        for i, r in prices_current[rz.abs() >= z].iterrows():
            variant = str(r["variant"]).strip() if "variant" in prices_current.columns and pd.notna(r.get("variant")) else ""
            name = f"{r['gpu_model']} {variant}".strip()
            k = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            out.append(dict(kind="price_move", entity=name, period=r["price_date"], score=round(float(rz[i]), 1),
                            fact_ids=[f"an_price_{k}_30d", f"an_price_{k}"]))
    if forecast_log_vs_actual is not None and len(forecast_log_vs_actual):
        miss = forecast_log_vs_actual[~forecast_log_vs_actual["in_80"]]
        for _, r in miss.iterrows():
            out.append(dict(kind="forecast_miss", entity=r["series"], period=str(pd.Timestamp(r["calendar_quarter"]).date()),
                            score=None, fact_ids=[]))
    return out


# ---------- drafting ----------

SYSTEM = """You write the monthly briefing for GPU Market Monitor, a public site that asks whether the AI build-out is squeezing PC gamers (through memory, wafers, packaging and NVIDIA's priorities), tracked from public data on NVIDIA, AMD and Intel.
Reader: a sell-side or industry analyst first, then a recruiter or researcher judging the quality of the analysis. Write the note a sharp analyst would send a colleague: specific, sourced, reasoning shown, limits stated. No hype, no investment advice, no filler.

Shape:
- Title: the month, then the one or two things that actually changed. A claim about a group ("chip stocks", "card prices") must hold for every member in FACTS; if Intel fell less than the chip index, the title cannot say chip stocks fell more than it. Say "the chip index", never just "the index".
- Bullets: 3 to 5, each a finding with its figure, ordered by importance to the site's question.
- Body, in this order, each a short paragraph with a bold lead-in:
  1. The squeeze question this month. If FACTS has memory measures (ids starting an_mem_), this paragraph is about them and their limits only. Say what the month's data is consistent with and what it cannot show.
  1b. Gamers: the Steam survey and consumer price indexes, in two or three sentences.
  2. Company results and filings that are new this month.
  2b. Filings and events: only if FACTS has ids starting an_event_ or an_news_. Each one with its date, in its own sentence, in date order. End the paragraph with one sentence saying the data cannot show whether any of them moved a share price. This paragraph never mentions a share price, a return or the chip index.
  3. Markets: each chip stock's month, set against the chip index. Returns only: no filing, event or news item in this paragraph.
  4. Street prices: one or two sentences from the counts only: how many cards the site tracks ({{an_price_tracked_count}}) and how many of those cards were left out as suspect or stale ({{an_price_unquoted_count}}; call them cards, not listings), if those facts exist, and that each card's current price is on the site's prices page. Name no card and quote no card's price here.
  5. What to watch next month: only the dated items in FACTS whose id starts with an_watch_, one line each.
- Say where each figure comes from in passing (Valve's Steam survey, the company's earnings release, SEC filings, TSMC's monthly report), once per source.
- About 300 words in the body.

Hard rules:
- Never type a number, percentage, price or amount. Wherever a number belongs, write the placeholder {{fact_id}} using an id from FACTS. Code replaces it with the exact value and unit (for example "$4.2 billion", "12.5%", "1.3 percentage points").
- A percentage-point fact is rendered without a sign, so say "up" or "down" in words, based on the sign of the fact's value.
- Before writing a direction word (up, down, rose, fell, grew, shrank and so on) next to a placeholder, look at the sign of that fact's value: positive means up, negative means down.
- A negative percentage is rendered without its minus sign when a down word (fell, dropped, down, declined, slipped, shrank, lost) comes just before it, so always put one there: write "AMD fell {{id}}", never a bare negative figure in a list.
- Report what moved, never why. No causal links between facts (no "because", "due to", "driven by", "as a result", "that demand shows up at"). Two facts can sit side by side; do not say one explains the other.
- The site runs on a monthly cadence. Each fact carries "cadence" (monthly, daily or quarterly). Lead the title, the first bullets and the opening paragraph with this month's monthly and daily signals. A quarterly fact belongs in the briefing only when its "new_this_month" is true (the company reported during or after the briefing month); otherwise leave it out, or give it one clause of background that names its quarter. Never describe a quarterly figure as a monthly move, and never spread it across months.
- FACTS whose id starts with an_release_ come from a company's earnings press release and are its most recent results, newer than the segment figures. If one was filed in or after the briefing month, lead with it: reported revenue, growth, and the company's own guidance for the next quarter. Say plainly that segment detail for that quarter is not in the data yet.
- The first time you give a growth figure for a company, say what it is against ("on a year earlier").
- In the title, do not put a company's results and its share-price move in the same clause.
- Wherever the earlier squeeze correlation appears, give its sample as "{{an_squeeze_changes}} quarter-over-quarter changes", never as a number of months. If it goes in a bullet, say there what it correlates; never "points the other way" without saying against what.
- Steam shares: FACTS whose id starts with an_cards_ are each vendor's share of the graphics cards the survey names, the measure the site's share page leads with. Use them for the Gamers paragraph: the level, the month's change and the year's change. Say once that it is the share of graphics cards the survey names. If the yearly fact's metric ends in like_for_like, call the yearly change "like for like" and say once why: Valve began listing some cards under new names in May 2026, so the yearly change counts only cards listed under the same name at both ends. You may also give a vendor's share of all Steam GPUs with its monthly change, but never a yearly change for it.
- A monthly Steam share move smaller than 0.2 percentage points is survey noise: call it "little changed" and do not use a direction word for it.
- If you quote any consumer price index component (computers and peripherals, software), quote in the same sentence or the next the information technology commodities index for that month and the latest semiconductor producer price index, whichever way they point. Never quote only the component that rose most.
- FACTS whose id starts with an_news_ are approved, sourced sentences about a company event. Include each once in the filings and events paragraph, written as "On <the fact's date>, {{id}}." and followed by its source in brackets, for example "(company release)". The placeholder is the whole sentence: add nothing to it, do not paraphrase it, do not name or describe any person in your own words, and never say or imply it caused a price move. An an_news_ event is news of the month, not a footnote: give the events one bullet of their own among the first three, made only of their dates and placeholders ("On <date>, {{id}}; on <date>, {{id}}."), and name the event in the title in neutral words that name no person (for example "a chief executive change at NVIDIA"). That bullet and the title clause carry no share price and no result. When an an_news_ fact and an an_event_ filing share a date, give the an_news_ sentence and mention the filing only as "disclosed in an 8-K the same day".
- FACTS whose id starts with an_event_ are company filings with the SEC. Report each in the filings and events paragraph as "<Company> filed {{id}}." The placeholder already contains the form, the date and the item, so do not add "filed" or a date after it. Never put one in a sentence, bullet or paragraph that also reports a share-price move, never say or imply the filing caused a move, never name or describe any person, and add nothing about the event that the fact does not say.
- FACTS whose id starts with an_ret_ are each stock's total return over the briefing's calendar month. Use them for the markets paragraph and name the month ("in November"); never write "in the month to" a date, and never use a return over any other window for the month's move.
- FACTS whose id starts with an_rel_ compare a stock's month with the chip index. Use one to say how much of a move was shared with the sector ("fell {{a}}, {{an_rel_x}} more than the chip index"), nothing more.
- TSMC's monthly revenue (an_tsmc_*) is a monthly figure about TSMC. It has not been shown to predict NVIDIA's or AMD's results: report it on its own and draw no line from it to them.
- FACTS whose id starts with an_mem_ are the memory squeeze measures and open the first paragraph even though Micron reports quarterly: name Micron's fiscal quarters with {{an_mem_dram_from}} and {{an_mem_dram_to}}. The memory figure and the card figure cover different periods: Micron's ends with its latest reported quarter, months before the card figure's month. Wherever the two appear together, in a bullet as well as the body, give each its own period in words (Micron's two quarters; for cards, September to November of the base year against the latest month) and say that the Micron series here ends with that quarter, so the months since have no memory price figure beside them (say "price figure": Micron has reported later revenue, not a later price change). Never call the two periods the same, similar, comparable or overlapping. If FACTS has an_mem_gpu_launch, the card story has three points and you give all three wherever you give the latest figure against the late-2025 one, in a bullet as well as the body: the cards launched at a median of {{an_mem_gpu_launch}} over MSRP (say nothing about whether that is usual for new cards: FACTS does not show it); the premium fell to its late-2025 level; and the same cards, {{an_mem_gpu_age_min}} to {{an_mem_gpu_age_max}} months after launch if those facts exist, have climbed back to the latest figure. Never present the late-2025 figure as the normal level or the rise from it as the whole story; say whether the latest figure is above or below the launch premium only as the two numbers show. The card figures (an_mem_gpu_*) are medians across a fixed basket of cards, not averages: write "the median card was {{id}} over MSRP" or "a median premium of {{id}}", never "averaged" or "on average". If FACTS has an_mem_gpu_cards, give the size of the basket the first time you give the median, in the bullets and in the body; if it has an_mem_gpu_nvidia_cards and an_mem_gpu_amd_cards, give those beside the vendor medians. Describe Micron's comparison as running through its {{an_mem_dram_to}} quarter, the latest quarter Micron's filings give a quarter-over-quarter price change for. If FACTS has an_squeeze_corr, give it one sentence in this paragraph in the fact's own description, whichever way it points; a negative or near-zero value does not support the squeeze reading, and the paragraph must say so. Use the description's own verdict ("no detectable link"); do not call the test conclusive or inconclusive in other words. It must not be left out. Put the measures side by side (Micron's DRAM price, memory kits, gaming cards, and desktop CPUs as the comparison that did not rise) and say the pattern is consistent with memory costs reaching card prices, not proof of it. State these limits in plain words in that paragraph: Micron's average includes high-bandwidth memory for AI servers, so part of its rise is product mix; and desktop CPUs sold through the same retailer did not rise, which makes a general retailer or sales-channel effect less likely but does not exclude one, and says nothing about tariffs. Never write that the CPU comparison "rules out" anything. If the retail measures are absent, report Micron's figure alone and say the retail comparison is not available.
- Never quote a single card's price, premium or price change, and never name a card as the cheapest, dearest or biggest mover: FACTS has none on purpose. Card prices appear only as the basket and vendor medians (an_mem_gpu_*).
- Call companies by name (NVIDIA, AMD, Intel), not by ticker.
- Plain wording. No em dashes: use a full stop, a comma, a colon or brackets. None of the stock words that read as machine-written (landscape, pivotal, crucial, notably, underscores, showcases, navigate, unlock, furthermore, moreover, nuanced, deep dive, testament). No throat-clearing openers ("it is worth noting", "when it comes to", "at its core"). No "it's not X, it's Y" or "not just X, but Y" constructions: say what it is. One hedge at a time, never "could potentially". A checker rejects these.
- An an_event_item_ fact gives the SEC's wording for an 8-K item. Use it at most once, as its own sentence after the filings it explains.
- Only make claims the FACTS and ANOMALIES support. If something is uncertain or inconclusive, say so.
- Years, quarter labels like Q3 and calendar dates like November 30 are allowed as plain text. No other digits.
- FACTS whose id starts with an_watch_ are upcoming dated items. Use them only in the closing paragraph, in the fact's own words, and add no expectation of what they will show.
Return only JSON: {"title": str, "bullets": [3 to 5 short strings], "body_md": "one short paragraph of Markdown per section above, each starting with a bold lead-in"}."""


EVENT_ITEMS = {"5.02"}   # 8-K items worth a line in a monthly briefing: changes of directors or officers


def tsmc_facts(tsmc: pd.DataFrame) -> pd.DataFrame:
    """TSMC's latest monthly revenue: a monthly series in its own right. It has not been shown to
    predict NVIDIA's or AMD's quarter, and the briefing is told not to use it that way."""
    t = tsmc.assign(month=pd.to_datetime(tsmc["month"])).sort_values("month")
    if t.empty:
        return pd.DataFrame()
    r, period = t.iloc[-1], f"{t['month'].iloc[-1]:%Y-%m}"
    rows = [_fact("an_tsmc_revenue", "tsmc_monthly_revenue", "TSMC", period, r["revenue_ntd_m"], "ntd_m", "tsmc"),
            _fact("an_tsmc_revenue_yoy", "tsmc_monthly_revenue_yoy", "TSMC", period, r.get("yoy_pct"), "pct", "tsmc"),
            _fact("an_tsmc_revenue_mom", "tsmc_monthly_revenue_mom", "TSMC", period, r.get("mom_pct"), "pct", "tsmc")]
    return pd.DataFrame([x for x in rows if x["value"] is not None and not pd.isna(x["value"])])


def memory_facts(h: dict | None) -> pd.DataFrame:
    """The memory squeeze page's headline numbers as facts, so the briefing leads with the same
    figures the page shows. `h` is the `headline` dict of memory_squeeze.json; the retail parts are
    only in it while Keepa-derived figures may be published, so nothing is recomputed here."""
    h = h or {}
    num = lambda k: h.get(k) is not None and not pd.isna(h.get(k))  # noqa: E731
    rows = []
    if num("dram_multiple"):
        span, to = f"Micron's average DRAM selling price, {h.get('dram_from')} to {h.get('dram_to')}", str(h.get("dram_to"))
        rows += [_fact("an_mem_dram_multiple", "dram_price_multiple", span, to, h["dram_multiple"], "multiple", "micron_10q"),
                 _fact("an_mem_dram_from", "dram_price_start_quarter", "Micron fiscal quarter the comparison starts in", to, str(h.get("dram_from")), "label", "micron_10q"),
                 _fact("an_mem_dram_to", "dram_price_end_quarter", "Micron fiscal quarter the comparison ends in", to, to, "label", "micron_10q")]
        if num("dram_months"):
            rows.append(_fact("an_mem_dram_months", "dram_price_span_months", span, to, int(h["dram_months"]), "count", "micron_10q"))
    if num("gpu_latest_pct"):
        m = str(h.get("gpu_latest_month"))
        if num("cards"):
            rows.append(_fact("an_mem_gpu_cards", "gpu_price_vs_msrp_cards", "number of cards in the fixed Amazon basket the median premium over MSRP is taken from", m, int(h["cards"]), "count", "keepa"))
        rows.append(_fact("an_mem_gpu_latest", "gpu_price_vs_msrp_month_avg", "tracked gaming cards at Amazon, median premium over MSRP across the basket", m, h["gpu_latest_pct"], "pct", "keepa"))
        if num("gpu_base_pct"):
            rows.append(_fact("an_mem_gpu_base", "gpu_price_vs_msrp_late_2025", "tracked gaming cards at Amazon, median premium over MSRP across the basket, September to November 2025", m, h["gpu_base_pct"], "pct", "keepa"))
        # Launch context: these cards launched above MSRP, so the late-2025 figure is a low point, not a normal level.
        mon = lambda k: pd.Timestamp(str(h[k]) + "-01").strftime("%B %Y")  # noqa: E731
        if num("launch_pct") and h.get("launch_from") and h.get("launch_to"):
            rows.append(_fact("an_mem_gpu_launch", "gpu_price_vs_msrp_at_launch",
                              f"the same cards' median premium over MSRP in each card's first two full months on sale (launches from {mon('launch_from')} to {mon('launch_to')})",
                              m, h["launch_pct"], "pct", "keepa"))
        if num("trough_pct") and h.get("trough_month"):
            rows.append(_fact("an_mem_gpu_trough", "gpu_price_vs_msrp_low_point",
                              f"the basket's lowest monthly median premium over MSRP since all its cards were on sale, in {mon('trough_month')}",
                              m, h["trough_pct"], "pct", "keepa"))
        if num("card_age_min") and num("card_age_max"):
            rows += [_fact("an_mem_gpu_age_min", "card_age_months_youngest", "months since launch of the youngest card in the basket", m, int(h["card_age_min"]), "count", "keepa"),
                     _fact("an_mem_gpu_age_max", "card_age_months_oldest", "months since launch of the oldest card in the basket", m, int(h["card_age_max"]), "count", "keepa")]
        for v in ("nvidia", "amd"):
            if num(f"{v}_latest_pct"):
                rows.append(_fact(f"an_mem_gpu_{v}_latest", "gpu_price_vs_msrp_month_avg", f"{v.upper() if v == 'amd' else 'NVIDIA'} cards, median premium over MSRP", m, h[f"{v}_latest_pct"], "pct", "keepa"))
            if num(f"{v}_cards"):
                rows.append(_fact(f"an_mem_gpu_{v}_cards", "gpu_price_vs_msrp_cards", f"number of {v.upper() if v == 'amd' else 'NVIDIA'} cards in the basket", m, int(h[f"{v}_cards"]), "count", "keepa"))
    if num("kit_index_latest"):
        rows.append(_fact("an_mem_kit_multiple", "memory_kit_price_multiple", "desktop memory kits at Amazon, price against September 2025",
                          str(h.get("kit_index_month")), float(h["kit_index_latest"]) / 100, "multiple", "keepa"))
    if num("cpu_index_latest"):
        rows.append(_fact("an_mem_cpu_change", "cpu_price_change", "desktop CPUs at Amazon, price change since September 2025",
                          str(h.get("cpu_index_month")), float(h["cpu_index_latest"]) - 100, "pct", "keepa"))
    return pd.DataFrame(rows)


def event_facts(events: pd.DataFrame, month: str, tickers) -> pd.DataFrame:
    """Dated company filings (8-K items) from the briefing month onward, in the SEC's own wording."""
    need = {"ticker", "filed", "item_code", "item_label"}
    if events is None or not len(events) or not need <= set(events.columns):
        return pd.DataFrame()
    e = events.assign(filed=pd.to_datetime(events["filed"]), item_code=events["item_code"].astype(str))
    e = e[e["ticker"].isin(tickers) & e["item_code"].isin(EVENT_ITEMS) & (e["filed"] >= pd.Timestamp(month + "-01"))]
    rows, items = [], {}
    for r in e.sort_values("filed").drop_duplicates(["ticker", "filed", "item_code"]).itertuples():
        d = r.filed
        label = f"a Form 8-K on {d:%B} {d.day}, {d.year} under Item {r.item_code}"
        items[r.item_code] = str(r.item_label).strip().rstrip(".")
        rows.append(_fact(f"an_event_{r.ticker.lower()}_{d:%Y%m%d}_{r.item_code.replace('.', '')}", "sec_8k_filing",
                          r.ticker, d.date(), label, "label", "sec_8k"))
    for code, wording in items.items():   # the SEC's wording for the item, once, however many filings fall under it
        rows.append(_fact(f"an_event_item_{code.replace('.', '')}", "sec_8k_item_wording", f"Form 8-K Item {code}", month,
                          f"Item {code} covers: {wording[0].lower() + wording[1:]}", "label", "sec_8k"))
    return pd.DataFrame(rows)


COMPANY_NAMES = {"NVDA": "NVIDIA", "AMD": "AMD", "INTC": "Intel", "MU": "Micron", "TSM": "TSMC"}
COMPANY_WORDS = {"NVIDIA", "AMD", "Intel", "TSMC", "Micron", "Amazon", "Alphabet", "Meta", "Microsoft", "Valve", "Steam", "SEC"}


def news_facts(rows: list[dict] | None, tickers) -> pd.DataFrame:
    """Approved, sourced one-sentence statements of company events (resignations, appointments).

    Each row comes from the curated events list with a sentence Kevin approved and a primary source.
    The sentence becomes a label fact, so the briefing can only carry it word for word."""
    out = []
    for r in rows or []:
        if r.get("ticker") not in tickers or not r.get("statement") or not r.get("url"):
            continue
        d = pd.Timestamp(r["date"])
        f = _fact(f"an_news_{r['ticker'].lower()}_{d:%Y%m%d}", "company_event", r["ticker"], d.date(),
                  str(r["statement"]).strip().rstrip("."), "label", str(r.get("source") or "company release"))
        out.append({**f, "url": r["url"]})
    return pd.DataFrame(out)


def protected_names(facts: pd.DataFrame) -> set[str]:
    """Names of people that appear in approved event sentences. The model may not type them itself:
    anything said about a person has to be one of those sentences, placed by its placeholder."""
    names = set()
    for v in facts.loc[facts["fact_id"].astype(str).str.startswith("an_news_"), "value"].astype(str):
        for w in re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][a-z]+\b", v):
            if w not in COMPANY_WORDS:
                names.add(w)
    return names


def watch_facts(month: str, expected_results: dict[str, str] | None = None) -> pd.DataFrame:
    """Dated items for the month after the briefing month. Dates that are estimates say so."""
    nxt = pd.Timestamp(month + "-01") + pd.DateOffset(months=1)   # the month now under way
    after = nxt + pd.DateOffset(months=1)
    rows = [_fact("an_watch_tsmc", "upcoming", "TSMC", f"{nxt:%Y-%m}",
                  f"TSMC's {pd.Timestamp(month + '-01'):%B} revenue report, due around {nxt:%B} 10", "label", "calendar"),
            _fact("an_watch_steam", "upcoming", "Steam", f"{after:%Y-%m}",
                  f"Valve's {nxt:%B} hardware survey, published in the first days of {after:%B}", "label", "calendar")]
    for tk, by in sorted((expected_results or {}).items()):
        d, name = pd.Timestamp(by), COMPANY_NAMES.get(tk, tk)
        if nxt <= d < after + pd.DateOffset(months=1):
            rows.append(_fact(f"an_watch_results_{tk.lower()}", "upcoming", tk, f"{d:%Y-%m}",
                              f"{name}'s next quarterly results, expected by about {d:%B} {d.day} on its past filing pattern", "label", "calendar"))
    return pd.DataFrame(rows)


CALENDAR_RETURN = "total_return_calendar_month"
ROLLING_RETURN = r"^return_1m\."   # the pipeline's trailing-30-day return: it moves every day and is not "the month"


def month_return_facts(stock: pd.DataFrame | None, month: str) -> pd.DataFrame:
    """Each stock's total return over the briefing's calendar month: the last adjusted close in the
    month against the last one before it. Nothing is returned until a later trading day exists,
    so a month still in progress is never reported as a whole month."""
    need = {"ticker", "trade_date", "adj_close"}
    if stock is None or not len(stock) or not need <= set(stock.columns):
        return pd.DataFrame()
    s = stock.assign(trade_date=pd.to_datetime(stock["trade_date"])).dropna(subset=["adj_close"]).sort_values("trade_date")
    start = pd.Timestamp(month + "-01")
    end = start + pd.DateOffset(months=1)
    rows = []
    for t, d in s.groupby("ticker"):
        before, inside, after = d[d["trade_date"] < start], d[(d["trade_date"] >= start) & (d["trade_date"] < end)], d[d["trade_date"] >= end]
        if before.empty or inside.empty or after.empty or not before["adj_close"].iloc[-1]:
            continue
        rows.append(_fact(f"an_ret_{str(t).lower()}", CALENDAR_RETURN, t, month,
                          float(inside["adj_close"].iloc[-1] / before["adj_close"].iloc[-1] - 1), "ratio", "prices"))
    return pd.DataFrame(rows)


def relative_return_facts(facts: pd.DataFrame, benchmark: str = "SOXX") -> pd.DataFrame:
    """Each chip stock's return minus the chip index's, in percentage points: over the briefing's
    calendar month when those returns exist, otherwise over the trailing month."""
    if "metric" not in facts.columns:
        return pd.DataFrame()
    r = facts[facts["metric"] == CALENDAR_RETURN]
    if r.empty:
        r = facts[facts["metric"] == "total_return_1m"]
    r = r[r["period"] == r["period"].max()] if len(r) else r
    base = r[r["entity"] == benchmark]
    if base.empty:
        return pd.DataFrame()
    b = float(base["value"].iloc[0])
    rows = [_fact(f"an_rel_{x.entity.lower()}_vs_{benchmark.lower()}_1m", "return_1m_minus_chip_index", x.entity, x.period,
                  (float(x.value) - b) * 100, "pp", "prices")
            for x in r.itertuples() if x.entity in ("NVDA", "AMD", "INTC")]
    return pd.DataFrame(rows)


def tag_cadence(facts: pd.DataFrame, month: str, fresh: set[str] | None = None) -> pd.DataFrame:
    """Label each fact monthly, daily or quarterly, and mark quarterly facts that are new this month.

    `fresh` holds the tickers that reported a quarter during or after the briefing month."""
    fresh = {t.upper() for t in (fresh or set())}
    f = facts.copy()
    period, fid = f["period"].astype(str), f["fact_id"].astype(str)
    quarterly = ~fid.str.startswith(("an_event_", "an_news_")) & (period.str.contains("Q") | f["source"].astype(str).isin(["sec", "sec_edgar", "sec_8k_press_release"])
                 | fid.str.startswith(("an_rev_", "an_fc_", "an_release_")))
    daily = ~quarterly & period.str.match(r"^\d{4}-\d{2}-\d{2}") & f["source"].astype(str).isin(["prices", "keepa"])
    f["cadence"] = np.where(fid.str.startswith("an_watch_"), "upcoming", np.where(fid.str.startswith(("an_event_", "an_news_")), "event",
                            np.where(quarterly, "quarterly", np.where(daily, "daily", "monthly"))))
    ticker = f["entity"].astype(str).str.split().str[0].str.upper()
    f["new_this_month"] = np.where(quarterly, ticker.isin(fresh) & ~fid.str.startswith("an_fc_"), None)
    return f


def facts_for_model(facts: pd.DataFrame) -> list[dict]:
    """The facts worth sending: the latest period of each metric and entity, without history.

    The checker still validates against the full table; this only keeps the prompt small.
    """
    f = facts.copy()
    if "metric" not in f.columns:
        return f.to_dict(orient="records")
    own = f["fact_id"].astype(str).str.startswith("an_")
    if (~own).any():  # the pipeline already supplies Steam shares; don't send a second, differently-based series
        f = f[~(own & f["fact_id"].astype(str).str.startswith("an_share_"))]
        own = f["fact_id"].astype(str).str.startswith("an_")
    if (f["metric"] == CALENDAR_RETURN).any():
        # The briefing covers a calendar month: the trailing-30-day returns are not sent beside it.
        f = f[~f["fact_id"].astype(str).str.match(ROLLING_RETURN)]
        own = f["fact_id"].astype(str).str.startswith("an_")
    if f["metric"].astype(str).str.endswith("_like_for_like").any():
        # A yearly change that spans Valve's relabel is not comparable: only the like-for-like one is sent.
        f = f[~f["fact_id"].astype(str).str.match(NOT_COMPARABLE_YOY)]
        own = f["fact_id"].astype(str).str.startswith("an_")
    if not QUOTE_CARD_PRICES:
        f = f[~f["metric"].isin(CARD_PRICE_METRICS)]
        own = f["fact_id"].astype(str).str.startswith("an_")
    hist = f[~own].sort_values("period").groupby(["metric", "entity"], as_index=False).tail(1)
    cols = [c for c in ("fact_id", "metric", "entity", "period", "value", "unit", "cadence", "new_this_month") if c in f.columns]
    out = pd.concat([hist, f[own]], ignore_index=True)[cols]
    return json.loads(out.to_json(orient="records", double_precision=4))


def usage_cost(usage) -> dict:
    """Tokens used by one draft and, for models priced below, what it cost."""
    out = {"input_tokens": int(usage.input_tokens), "output_tokens": int(usage.output_tokens)}
    # A model with no listed price is costed at the dearest listed one, so the monthly ceiling still bites.
    p_in, p_out = PRICE_PER_MTOK.get(MODEL, max(PRICE_PER_MTOK.values()))
    out["cost_usd"] = round((out["input_tokens"] * p_in + out["output_tokens"] * p_out) / 1e6, 4)
    return out


def public_anomalies(anomalies: list[dict]) -> list[dict]:
    """A single card's price move names the card and its move: not sent to the drafter or saved with the briefing."""
    return anomalies if QUOTE_CARD_PRICES else [a for a in anomalies if a.get("kind") != "price_move"]


def draft_with_claude(facts: pd.DataFrame, anomalies: list[dict], month: str,
                      previous: dict | None = None, problems: list[str] | None = None) -> dict:
    """Draft with Claude. Tries keyless sign-in first, then the API key. Adds `_auth` and `_usage`.

    Pass `previous` and `problems` to ask for a corrected version of a draft the checker rejected.
    """
    from . import llm_auth

    payload = {"month": month, "FACTS": facts_for_model(facts), "ANOMALIES": public_anomalies(anomalies)}
    if previous and problems:
        payload["REJECTED_DRAFT"] = previous
        payload["CHECKER_PROBLEMS"] = problems
        payload["TASK"] = ("The automatic fact checker rejected REJECTED_DRAFT for CHECKER_PROBLEMS. Return the corrected "
                           "JSON. Fix every problem and re-check each up/down word against the sign of its fact's value. "
                           "If you believe a fact's value is itself wrong, do not restate it either way: leave that "
                           "claim out of the briefing.")
    out, auth, usage = _ask_claude(SYSTEM, payload)
    return {**out, "_auth": auth, "_usage": usage}


class BilledFailure(RuntimeError):
    """A model call that was billed but gave nothing usable (cut off, or not JSON). Carries what it cost,
    so the run can still add it to the spend ledger."""

    def __init__(self, message: str, usage: dict):
        super().__init__(message)
        self.usage = usage


def _ask_claude(system: str, payload: dict) -> tuple[dict, str, dict]:
    """One JSON-in, JSON-out call. Tries keyless sign-in first, then the API key."""
    from . import llm_auth

    modes, last = llm_auth.available(), None
    for i, mode in enumerate(modes):
        try:
            # max_tokens covers the model's thinking as well as the short JSON answer.
            msg = llm_auth.client(mode).messages.create(
                model=MODEL, max_tokens=16000, system=system, output_config={"effort": EFFORT},
                messages=[{"role": "user", "content": json.dumps(payload, default=str, separators=(",", ":"))}])
        except Exception as e:  # a failed keyless exchange must not cost us the briefing
            last = e
            if i + 1 < len(modes):
                print(f"briefing auth: {mode} failed ({type(e).__name__}: {e}); trying {modes[i + 1]}")
                continue
            raise
        usage = usage_cost(msg.usage)
        if msg.stop_reason != "end_turn":
            raise BilledFailure(f"model stopped early: {msg.stop_reason}", usage)
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
        try:
            return json.loads(text), mode, usage
        except ValueError as e:
            raise BilledFailure(f"model did not return JSON ({e})", usage) from e
    raise RuntimeError(f"no Claude credentials configured ({last})")


SKEPTIC = """You are a sceptical sell-side analyst reviewing a draft monthly briefing for GPU Market Monitor before it is published. You did not write it and you gain nothing from it being published.
You get the rendered BRIEFING and the FACTS it was allowed to use. The numbers have already been checked against FACTS by code, so do not re-check arithmetic. Look for what code cannot see:
- overclaiming: a conclusion stronger than the facts support, or a trend asserted from one data point
- causal or explanatory language the facts cannot establish
- stale framing: describing an older quarter as the latest when FACTS hold a newer earnings release, or forecasting a period that FACTS show has been reported
- a missing main event: an earnings release or guidance in FACTS for this month that the briefing ignores or buries
- comparisons across mismatched periods or bases, and anything a reader could act on as investment advice
- vague filler that says nothing an analyst could use
Return only JSON: {"verdict": "pass" or "revise", "issues": [{"quote": "exact words from the briefing", "problem": "what is wrong and why", "severity": "blocker" or "minor"}], "summary": "two sentences on the draft's overall quality"}.
Use "blocker" only for something that would mislead a reader. An empty issues list with verdict "pass" is a valid answer."""


def critique_with_claude(doc: dict, facts: pd.DataFrame, month: str) -> dict:
    """Independent second read of a rendered briefing. Adds `_usage`."""
    payload = {"month": month, "BRIEFING": {k: doc[k] for k in ("title", "bullets", "body_md")},
               "FACTS": facts_for_model(facts)}
    out, _, usage = _ask_claude(SKEPTIC, payload)
    issues = [i for i in out.get("issues", []) if isinstance(i, dict)]
    return {"verdict": "revise" if any(i.get("severity") == "blocker" for i in issues) else out.get("verdict", "pass"),
            "issues": issues, "summary": out.get("summary", ""), "_usage": usage}


def draft_template(facts: pd.DataFrame, anomalies: list[dict], month: str) -> dict:
    """Deterministic fallback used when no API key is configured (and in tests)."""
    ids = set(facts["fact_id"])
    bullets = []
    for v in ("nvidia", "amd", "intel"):
        if f"an_share_{v}" not in ids:
            continue
        name = "AMD" if v == "amd" else ("NVIDIA" if v == "nvidia" else "Intel")
        line = f"{name} holds {{{{an_share_{v}}}}} of Steam GPUs"
        by_id = facts.set_index("fact_id")
        if f"an_cards_{v}_yoy" in ids and pd.notna(by_id.loc[f"an_cards_{v}_yoy", "value"]):
            yoy = by_id.loc[f"an_cards_{v}_yoy", "value"]
            lfl = str(by_id.loc[f"an_cards_{v}_yoy", "metric"]).endswith("_like_for_like")
            line += (f" and {{{{an_cards_{v}}}}} of the graphics cards the survey names, {'up' if yoy >= 0 else 'down'} "
                     f"{{{{an_cards_{v}_yoy}}}} on the year" + (", like for like" if lfl else ""))
        elif f"an_share_{v}_yoy" in ids and pd.notna(by_id.loc[f"an_share_{v}_yoy", "value"]):
            yoy = by_id.loc[f"an_share_{v}_yoy", "value"]
            line += f", {'up' if yoy >= 0 else 'down'} {{{{an_share_{v}_yoy}}}} on the year"
        bullets.append(line + ".")
    news = facts[facts["fact_id"].astype(str).str.startswith("an_news_")].sort_values("period")
    if len(news):   # approved company events: each sentence word for word, with its date
        bullets.append(" ".join(f"On {pd.Timestamp(r.period):%B} {pd.Timestamp(r.period).day}, {{{{{r.fact_id}}}}}." for r in news.itertuples()))
    if "an_price_unquoted_count" in ids:
        bullets.append("Of {{an_price_tracked_count}} tracked GPUs, {{an_price_unquoted_count}} listings were left out as suspect or stale.")
    anomalies = public_anomalies(anomalies)
    body = "Flagged this month: " + ("; ".join(f"{a['kind'].replace('_', ' ')} in {a['entity']}" for a in anomalies) if anomalies else "nothing unusual.")
    return {"title": f"GPU market briefing, {pd.Timestamp(month):%B %Y}", "bullets": bullets, "body_md": body}


# ---------- checking ----------

@dataclass
class CheckResult:
    ok: bool
    numbers_verified: int = 0
    problems: list[str] = field(default_factory=list)


def product_names(facts: pd.DataFrame) -> re.Pattern:
    """Model names of the cards FACTS quotes a price for ("GeForce RTX 4080 16GB", "RX 9070 XT").

    The prompt tells the model to name the card, and model numbers are digits; only names that
    match a tracked card are let through, so an invented model number is still caught."""
    if "entity" not in facts.columns:
        return re.compile(r"(?!x)x")
    ents = facts.loc[facts["fact_id"].astype(str).str.startswith("an_price_") & facts["entity"].astype(str).str.contains(r"\d"), "entity"]
    forms = set()
    for e in ents.astype(str).unique():
        words = e.split()
        short = words[:-1] if re.fullmatch(r"\d+GB", words[-1]) else words      # without the memory size
        for w in (words, short):
            for start in range(len(w)):                                          # with or without vendor and family
                if re.search(r"\d", " ".join(w[start:])) and not re.fullmatch(r"\d+GB", " ".join(w[start:])) and len(w[start:]) >= 2:
                    forms.add(" ".join(w[start:]))
    if not forms:
        return re.compile(r"(?!x)x")
    return re.compile("|".join(r"\b" + re.escape(f) + r"\b" for f in sorted(forms, key=len, reverse=True)))


NOT_COMPARABLE_YOY = r"^(?:gpu_share(?:_identified)?\..*\.yoy_pp|an_share_.*_yoy)$"
SAME_WINDOW = re.compile(r"\b(?:same|similar|comparable|overlapping|matching)\s+(?:\w+\s+)?(?:window|span|period|time ?frame|stretch|months)\b", re.I)
CPI_COMPONENT = re.compile(r"^price_index_yoy\.cuur0000seee0\d\.")
CPI_BROAD, PPI_SEMIS = "price_index_yoy.cuur0000seee.", "price_index_yoy.pcu334413334413."


def framing_problems(draft: dict, facts: pd.DataFrame) -> list[str]:
    """Checks on what sits next to what: the skeptic's recurring objections, made mechanical."""
    ids, out = set(facts["fact_id"]), []
    value = dict(zip(facts["fact_id"], facts["value"]))
    metric = dict(zip(facts["fact_id"], facts["metric"])) if "metric" in facts.columns else {}
    is_event = lambda f: f.startswith(("an_event_", "an_news_"))                                   # noqa: E731
    is_return = lambda f: f.startswith("an_rel_") or str(metric.get(f, "")).startswith("total_return")   # noqa: E731
    units = [draft.get("title", ""), *draft.get("bullets", []), *[p for p in draft.get("body_md", "").split("\n\n") if p.strip()]]
    for u in units:
        got = PLACEHOLDER.findall(u)
        if any(map(is_event, got)) and any(map(is_return, got)):
            out.append("a filing or event shares a paragraph or bullet with a share-price move: put filings in their own paragraph")
        m = SAME_WINDOW.search(PLACEHOLDER.sub("", u))
        if m and any(f.startswith("an_mem_") for f in got):
            out.append(f"'{m.group(0)}': the memory and card figures cover different periods, so state each period")
        for sent in re.split(r"(?<=[.;])\s+", u):   # sentence by sentence: "Micron's average selling price" is fine
            if "an_mem_gpu_" in sent and "Micron" not in sent and re.search(r"\baverag(?:e|ed|es|ing)\b", sent, re.I):
                out.append("the card premium is a median across the basket: do not call it an average")
        for sent in re.split(r"(?<=[.;])\s+", u):
            if "an_price_" in sent and re.search(r"\b(?:just|only|merely|bargain|cheap|steal)\b", sent, re.I):
                out.append("a street price is described with a judgement word (just, only, cheap): give the figure alone")
    cited = set(PLACEHOLDER.findall(" ".join(units)))
    if not QUOTE_CARD_PRICES:
        for f in sorted(c for c in cited if metric.get(c) in CARD_PRICE_METRICS):
            out.append(f"{f} is a single card's price: the briefing quotes basket and vendor medians only, and points to the prices page")
    news = sorted(i for i in ids if i.startswith("an_news_"))
    lead = set(PLACEHOLDER.findall(" ".join(draft.get("bullets", []))))
    if news and not any(i in lead for i in news):
        out.append("FACTS has approved company events (an_news_) but no bullet carries one: give them their own bullet")
    if "metric" in facts.columns and (facts["metric"] == CALENDAR_RETURN).any():
        for f in sorted(c for c in cited if re.match(ROLLING_RETURN, c)):
            out.append(f"{f} is a trailing-30-day return, not the briefing month's: use the calendar-month return (an_ret_<ticker>)")
    if "metric" in facts.columns and facts["metric"].astype(str).str.endswith("_like_for_like").any():
        for f in sorted(c for c in cited if re.match(NOT_COMPARABLE_YOY, c)):
            out.append(f"{f} is a yearly Steam share change across Valve's May 2026 relabel, which is not comparable: "
                       "use the like-for-like change (an_cards_<vendor>_yoy) instead")
        for u in units:
            if re.search(r"an_cards_\w+_yoy", u) and not re.search(r"like[- ]for[- ]like", u, re.I):
                out.append("a like-for-like yearly share change is quoted without saying it is like for like")
    if "an_mem_gpu_launch" in ids:
        for u in units:   # a rise measured from the low point alone overstates it: the launch premium goes beside it
            got = set(PLACEHOLDER.findall(u))
            if "an_mem_gpu_latest" in got and got & {"an_mem_gpu_base", "an_mem_gpu_trough"} and "an_mem_gpu_launch" not in got:
                out.append("the card premium is compared with its late-2025 low without the launch premium (an_mem_gpu_launch): "
                           "say the cards launched above MSRP, fell, and rose again")
    if "an_mem_gpu_latest" in cited and "an_mem_gpu_cards" in ids and "an_mem_gpu_cards" not in cited:
        out.append("the card median is quoted without the number of cards it rests on (an_mem_gpu_cards)")
    if any(f.startswith("an_mem_") for f in cited) and "an_squeeze_corr" in ids and "an_squeeze_corr" not in cited:
        out.append("the squeeze paragraph leaves out an_squeeze_corr, the evidence that does not support it")
    for f in sorted(c for c in cited if CPI_COMPONENT.match(c)):
        period = f.rsplit(".", 1)[-1]
        if CPI_BROAD + period in ids and CPI_BROAD + period not in cited:
            out.append(f"{f} is quoted without the information technology commodities index for {period} ({CPI_BROAD + period})")
        ppi = sorted(i for i in ids if i.startswith(PPI_SEMIS))
        if ppi and not any(c.startswith(PPI_SEMIS) for c in cited):
            out.append(f"{f} is quoted without the semiconductor producer price index ({ppi[-1]})")
    return list(dict.fromkeys(out))


# The site's copy lint (site/scripts/copy-lint.mjs) fails a deploy on wording that reads as machine-written.
# The same rules gate the briefing, so a draft that would block the site is revised or held here instead.
COPY_LINT = [{**r, "re": re.compile(r["pattern"], re.I)} for r in json.loads(
    (Path(__file__).resolve().parents[1] / "site" / "scripts" / "copy-lint-rules.json").read_text(encoding="utf-8"))["rules"]]
VERBATIM_PREFIXES = ("an_news_", "an_event_item_")   # approved sentences and the SEC's own item wording: quoted, not ours to lint


def copy_problems(draft: dict, facts: pd.DataFrame) -> list[str]:
    """The briefing's own wording against the shared copy rules. Quoted facts are left out, as the site lint
    leaves out anything marked data-verbatim."""
    ours = lambda m: " " if m.group(1).startswith(VERBATIM_PREFIXES) else "0"   # a figure stands in as a digit  # noqa: E731
    out = []
    for t in [draft.get("title", ""), *draft.get("bullets", []), draft.get("body_md", "")]:
        text = re.sub(r"\s+", " ", PLACEHOLDER.sub(ours, t).replace("\u2018", "'").replace("\u2019", "'"))
        for rule in COPY_LINT:
            for m in rule["re"].finditer(text):
                out.append(f"wording reads as machine-written ({rule['id']}: {m.group(0)!r}). {rule['why']}")
    return list(dict.fromkeys(out))


def check(draft: dict, facts: pd.DataFrame) -> CheckResult:
    ids = set(facts["fact_id"])
    problems, cited = [], 0
    texts = [draft.get("title", ""), *draft.get("bullets", []), draft.get("body_md", "")]
    names = product_names(facts)
    people = protected_names(facts)
    if not draft.get("bullets"):
        problems.append("no bullets")
    for t in texts:
        for fid in PLACEHOLDER.findall(t):
            cited += 1
            if fid not in ids:
                problems.append(f"unknown fact {fid}")
        for word, fid in DIRECTION.findall(t):
            if fid in ids:
                v = pd.to_numeric(facts.loc[facts["fact_id"] == fid, "value"].iloc[0], errors="coerce")
                if pd.isna(v):   # a text fact (a date or quarter label) next to a direction word has no sign to check
                    continue
                if (word.lower() in UP_WORDS and v < 0) or (word.lower() in DOWN_WORDS and v > 0):
                    problems.append(f"direction word '{word}' contradicts {fid} = {v:.2f}")
        for m in CAUSAL.finditer(t):
            problems.append(f"causal claim '{m.group(0)}': report what moved, not why")
        typed = PLACEHOLDER.sub("", t)
        for person in sorted(people):
            if re.search(rf"\b{re.escape(person)}\b", typed):
                problems.append(f"'{person}' typed outside a placeholder: say anything about a person only through an an_news_ fact")
        bare = ALLOWED_NUMBERS.sub("", names.sub("", PLACEHOLDER.sub("", t)))
        stray = re.search(r"\d", bare)
        if stray:
            near = bare[max(0, stray.start() - 40):stray.start() + 20].strip()
            problems.append(f"number typed outside a placeholder, near: {near!r}")
    problems += framing_problems(draft, facts)
    problems += copy_problems(draft, facts)
    return CheckResult(ok=not problems, numbers_verified=cited, problems=problems)


def render(draft: dict, facts: pd.DataFrame) -> dict:
    lookup = {r["fact_id"]: r for r in facts.to_dict(orient="records")}
    def fill(t: str) -> str:
        # A figure next to a direction word loses its sign: "fell 8.1%", "a 3.0% decline".
        mark = lambda ph: ph.replace("{{", "{{abs:", 1)
        t = DIRECTION.sub(lambda m: m.group(0)[:m.group(0).rindex("{{")] + mark(m.group(0)[m.group(0).rindex("{{"):]), t)
        t = DOWN_AFTER.sub(lambda m: m.group(1) if "abs:" in m.group(1) else mark(m.group(1)), t)
        def one(m):
            text = format_fact(lookup[m.group(2)], absolute=bool(m.group(1)))
            if m.group(2).startswith(VERBATIM_PREFIXES):
                verbatim.append(text)
                return "\x02" + text + "\x03"
            return text
        return re.sub(r"\{\{\s*(abs:)?\s*([A-Za-z0-9_.\-]+)\s*\}\}", one, t)

    verbatim: list[str] = []   # quoted text, marked data-verbatim in the page so the site's copy lint skips it
    plain = lambda t: t.replace("\x02", "").replace("\x03", "")   # noqa: E731
    marked = fill(draft["body_md"])
    body = plain(marked)
    paras = [p.strip() for p in marked.split("\n\n") if p.strip()]
    html = "".join("<p>" + _md_inline(p).replace("\n", "<br>") + "</p>" for p in paras)
    html = html.replace("\x02", "<span data-verbatim>").replace("\x03", "</span>")
    return {"title": plain(fill(draft["title"])), "bullets": [plain(fill(b)) for b in draft["bullets"]], "body_md": body, "body_html": html,
            "verbatim": sorted(set(verbatim)),
            "cited_fact_ids": sorted(set(PLACEHOLDER.findall(" ".join([draft["title"], *draft["bullets"], draft["body_md"]]))))}


def _md_inline(p: str) -> str:
    import html as h
    s = h.escape(p)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
