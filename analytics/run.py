"""Entry point called by the scheduled pipeline: `python -m analytics.run`.

Use `--sample` to run against the synthetic development warehouse.
"""
from __future__ import annotations

import hashlib
import argparse
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

import json
import os
import traceback

from . import bottleneck, briefing, events, export, forecast, llm_auth, memory, news, prices, recap, squeeze
from .db import Warehouse

PRICES_TABLE = "fct_gpu_model_prices_daily"
PRICE_OUTPUTS = ("prices_current", "prices_weekly", "price_premium_monthly", "squeeze")
# Retired outputs, removed from the public data on every run.
# elasticity: AMD Steam share vs relative price. Steam's month-to-month sampling noise (1-2 pp) swamps
# any plausible price effect, and price responds to share, so the slope was not identifiable.
RETIRED_OUTPUTS = ("elasticity",)


def keepa_publishable() -> bool:
    """Keepa's licence lets us show prices and statistics, and only while the pipeline says so."""
    try:
        from gmm.export import keepa_publishable as ok
    except ImportError:
        return False
    return bool(ok())


def quarter_end(q) -> pd.Series:
    """First day after the calendar quarter that starts on `q`."""
    return pd.to_datetime(q) + pd.DateOffset(months=3)


MIN_GUIDANCE_QUARTERS = 4


def apply_guidance(out: dict, guidance: pd.DataFrame | None, required: bool):
    """Hold our total-revenue forecasts to the company's own guidance, quarter for quarter.

    Where guidance has been closer than our one-quarter-ahead forecast on the same quarters, the
    company's current guidance is shown for the next quarter (labelled as guidance) and ours is
    withdrawn. Our two-quarter-ahead figure stays only if it beats repeating last year's growth.
    When `required` and no guidance is available yet, total-revenue forecasts wait."""
    fc, summary = out["forecasts"].copy(), out["backtest_summary"].copy()
    shown = []
    for i, row in summary[summary["series"].str.endswith(" total")].iterrows():
        name, tk = row["series"], row["series"].split()[0]
        mine = fc["series"] == name
        g = guidance[guidance["ticker"] == tk] if guidance is not None and len(guidance) else pd.DataFrame()
        if not len(g):
            if required:
                fc = fc[~mine]
                summary.loc[i, ["published", "not_published_reason"]] = [False, "waiting on the comparison with company guidance"]
            continue
        scored = g[g["actual"].notna()]
        ours = out["horizon_errors"][name][1]["errors"]
        ours = ours.assign(calendar_quarter=pd.to_datetime(ours["calendar_quarter"]))
        both = scored.merge(ours, on="calendar_quarter", suffixes=("", "_ours"))
        summary.loc[i, "n_guidance"] = len(scored)
        summary.loc[i, "guidance_mape_pct"] = scored["ape_pct"].mean() if len(scored) else None
        summary.loc[i, "guidance_inside_range_pct"] = float(scored["inside_range"].astype(float).mean() * 100) if len(scored) else None
        summary.loc[i, "n_guidance_same_quarters"] = len(both)
        if len(both) < MIN_GUIDANCE_QUARTERS:
            continue
        g_mape = float(both["ape_pct"].mean())
        o_mape = float(((both["actual_ours"] - both["fc"]).abs() / both["actual_ours"]).mean() * 100)
        wins = g_mape < o_mape
        summary.loc[i, ["guidance_same_quarters_mape_pct", "h1_same_quarters_mape_pct", "guidance_beats_us"]] = [g_mape, o_mape, wins]
        # "Same as last quarter" on exactly those quarters, so all three columns compare like with like.
        nv = out["horizon_errors"][name][1].get("naive_errors")
        if nv is not None and len(nv):
            nv = nv.assign(calendar_quarter=pd.to_datetime(nv["calendar_quarter"]))
            nb = both[["calendar_quarter"]].merge(nv, on="calendar_quarter")
            if len(nb) == len(both):
                summary.loc[i, "naive_h1_same_quarters_mape_pct"] = float(((nb["actual"] - nb["fc"]).abs() / nb["actual"]).mean() * 100)
        if not wins:
            continue
        nxt = fc.loc[mine & (fc["h"] == 1), "calendar_quarter"]
        fc = fc[~(mine & (fc["h"] == 1))]
        h2, h2_yoy = row.get("h2_mape_pct"), row.get("h2_repeat_yoy_mape_pct")
        # A naive two-quarter figure next to fresher guidance says nothing: keep ours only if it is a
        # real model that beats repeating last year's growth.
        if not (bool(row.get("beats_naive")) and pd.notna(h2) and pd.notna(h2_yoy) and h2 < h2_yoy):
            fc = fc[~(fc["series"] == name)]
        cur = g[g["actual"].isna() & g["calendar_quarter"].isin(pd.to_datetime(nxt))] if len(nxt) else g.iloc[0:0]
        for r in cur.itertuples():
            shown.append(dict(series=name, calendar_quarter=r.calendar_quarter, p50=r.guide_mid, p10=r.guide_low,
                              p90=r.guide_high, kind="guidance"))
    return fc.reset_index(drop=True), summary, pd.DataFrame(shown, columns=["series", "calendar_quarter", "p50", "p10", "p90", "kind"])


# The site published its own revenue forecasts until 2 December 2026. They were withdrawn because the
# backtest showed they added little: company guidance was closer for all three companies, and only one
# series cleared the bar against repeating the last quarter, by a hair. The backtest that shows this,
# guidance against results, and the forecasts already logged all stay public. Nothing new is forecast.
PUBLISH_MODEL_FORECASTS = os.environ.get("GMM_PUBLISH_MODEL_FORECASTS", "") == "1"
DISCONTINUED = {"date": "2026-12-02",
                "reason": "Model forecasts were withdrawn. In the backtest, each company's own guidance was closer "
                          "than the model for all three companies, and the model beat simply repeating the last "
                          "quarter for only one of them, narrowly. Forecasts already logged stay in the log and "
                          "will still be scored against results as they are reported. No new forecast is made."}


def run_forecasts(seg: pd.DataFrame, capex: pd.DataFrame, guidance: pd.DataFrame | None = None, require_guidance: bool = False):
    out = forecast.run(seg, capex)
    if out is None:
        return f"not enough history yet (need {forecast.MIN_LEN} quarters per series)"
    fc, summary, guide_rows = apply_guidance(out, guidance, require_guidance)
    if not PUBLISH_MODEL_FORECASTS:
        # The backtest summary above is kept; the forward numbers are not published, logged or passed on.
        fc = fc.iloc[0:0]
        out["company_totals"] = out["company_totals"].iloc[0:0]
        out["capex_baseline"] = {k: v for k, v in out["capex_baseline"].items() if k != "next_two_quarters"}
    out["forecasts"] = fc
    fc = fc.copy()
    origin = pd.to_datetime(out["history"]["calendar_quarter"]).max()
    fc["origin_quarter"] = origin
    fc["logged_at"] = pd.Timestamp.now(tz="UTC").tz_localize(None)
    fc["method_version"] = forecast.METHOD_VERSION

    # Forecast log: keep the first forecast made from each origin, so the scorecard can't be rewritten.
    log_path = export.STATE / "forecast_log.csv"
    log = (pd.read_csv(log_path, parse_dates=["calendar_quarter", "origin_quarter", "logged_at"])
           if log_path.exists() else fc.iloc[0:0])
    # Entries logged before FORECAST_LOG_VALID_FROM were made from segment data later found to be
    # mislabelled at the source, before any had come due. They were removed then and are disclosed
    # with the scorecard (VOIDED) rather than scored. Nothing is removed from the log any more.
    log = log[pd.to_datetime(log["logged_at"]) >= FORECAST_LOG_VALID_FROM]
    chain_ok = verify_log_chain(log)
    if "method_version" not in log.columns:
        log["method_version"] = 1
    log["method_version"] = log["method_version"].fillna(1).astype(int)
    # A change of method logs a new forecast next to the old one; nothing already logged is replaced.
    key = ["series", "origin_quarter", "h", "method_version"]
    new = fc.merge(log[key], on=key, how="left", indicator=True)
    new = new[new["_merge"] == "left_only"].drop(columns="_merge")
    # A forecast only counts if it was made before the quarter it predicts had ended. Filings arrive
    # weeks late, so the "next" quarter after the latest data can already be over (or even reported).
    new = new[new["logged_at"] < quarter_end(new["calendar_quarter"])]
    log = chain_log(pd.concat([log, new], ignore_index=True))
    export.STATE.mkdir(parents=True, exist_ok=True)
    log.to_csv(log_path, index=False)
    head = {"hash": log["row_hash"].iloc[-1] if len(log) else None, "rows": int(len(log)), "chain_intact": bool(chain_ok),
            "last_logged_at": pd.to_datetime(log["logged_at"]).max() if len(log) else None}
    # Printed so the run's own log on GitHub, which this code cannot edit, records the state of the forecast log.
    print(f"forecast log: {head['rows']} rows, head {head['hash']}, chain {'intact' if chain_ok else 'BROKEN'}")
    if not chain_ok:
        print("::error title=Forecast log::a logged forecast no longer matches its recorded hash")

    hist = out["history"].copy()
    hist["calendar_quarter"] = pd.to_datetime(hist["calendar_quarter"])
    log["calendar_quarter"] = pd.to_datetime(log["calendar_quarter"])
    # Only forecasts made with the current method count toward the scorecard: those are the ones the
    # site shows. Earlier-method entries stay in the log and are listed separately, never scored as ours.
    log["status"] = np.where(log["method_version"] == forecast.METHOD_VERSION, "published", "superseded_method")
    sc = log[pd.to_datetime(log["logged_at"]) < quarter_end(log["calendar_quarter"])]
    sc = sc.merge(hist, on=["series", "calendar_quarter"], how="inner")
    sc["ape_pct"] = (sc["p50"] - sc["actual"]).abs() / sc["actual"] * 100
    sc["in_80"] = (sc["actual"] >= sc["p10"]) & (sc["actual"] <= sc["p90"])
    cols = ["series", "calendar_quarter", "h", "model", "method_version", "status", "p50", "p10", "p90", "actual", "ape_pct", "in_80"]
    sc = sc.sort_values("calendar_quarter", ascending=False)
    shown, old = sc[sc["status"] == "published"], sc[sc["status"] != "published"]
    pending = log[(log["status"] == "published") & ~log.set_index(["series", "calendar_quarter"]).index.isin(
        hist.set_index(["series", "calendar_quarter"]).index)]
    export.write("forecast_scorecard", {
        "rows": shown[cols], "n": int(len(shown)), "method_version": forecast.METHOD_VERSION, "n_current_method": int(len(shown)),
        "superseded_rows": old[cols], "n_superseded": int(len(old)),
        "first_quarter_to_score": pending["calendar_quarter"].min() if len(pending) else None,
        "log": {**head, "logged_published": int((log["status"] == "published").sum()),
                "logged_superseded": int((log["status"] != "published").sum()),
                "how_to_verify": "each row's row_hash is the SHA-256 of the previous row's hash and the row's own fields; "
                                 "the head hash is printed in every pipeline run's log on GitHub"},
        "voided": VOIDED, "discontinued": None if PUBLISH_MODEL_FORECASTS else DISCONTINUED})
    public_log = log[["series", "model", "calendar_quarter", "h", "origin_quarter", "p50", "p10", "p90", "logged_at",
                      "method_version", "status", "prev_hash", "row_hash"]]

    series = pd.concat([
        hist.assign(p50=hist["actual"], p10=None, p90=None, kind="actual"),
        fc.assign(kind="forecast")[["series", "calendar_quarter", "p50", "p10", "p90", "kind"]],
        guide_rows,  # the company's own range, shown where it has been closer than our forecast
    ], ignore_index=True)
    export.write("forecasts", {"series": series[["series", "calendar_quarter", "p50", "p10", "p90", "kind"]],
                               "company_totals": out["company_totals"],
                               "origin_quarter": origin,
                               "discontinued": None if PUBLISH_MODEL_FORECASTS else DISCONTINUED})
    g = guidance if guidance is not None else pd.DataFrame()
    if len(g):
        g = g.assign(series=g["ticker"] + " total")
    # Tables for analysts who want to build their own view: clean history, every backtest forecast
    # with its outcome, and company guidance against what was reported.
    downloads = {"revenue_history": out["history"].sort_values(["series", "calendar_quarter"]),
                 "forecast_backtest": out["backtest_rows"], "forecast_log": public_log}
    if len(g):
        downloads["guidance_vs_actual"] = g
    for name, df in downloads.items():
        if len(df):
            export.write_csv(f"downloads/{name}", df)
    export.write("downloads/index", [{"file": f"downloads/{n}.csv", "rows": int(len(d)), "columns": list(d.columns)}
                                     for n, d in downloads.items() if len(d)])
    export.write("forecast_ladder", {"ladder": out["ladder"], "summary": summary,
                                     "guidance": g, "method_version": forecast.METHOD_VERSION,
                                     "discontinued": None if PUBLISH_MODEL_FORECASTS else DISCONTINUED})
    drivers = out["capex_drivers"]
    weak = [d["series"] for _, d in drivers.iterrows() if not forecast.driver_usable(d)] if not drivers.empty else []
    scen = forecast.scenarios(out)
    have = set(scen["series"]) if len(scen) else set()
    no_base = [d["series"] for _, d in drivers.iterrows() if d["series"] not in have and d["series"] not in weak] if not drivers.empty else []
    export.write("capex_scenarios", {"drivers": drivers, "baseline": out["capex_baseline"],
                                     "scenarios": scen, "discontinued": None if PUBLISH_MODEL_FORECASTS else DISCONTINUED,
                                     "suppressed": [{"series": n, "reason": "the link between capex and this revenue line "
                                                     "is not statistically distinguishable from zero"} for n in weak]
                                     + [{"series": n, "reason": "no forecast is published for this revenue line, so there is "
                                         "no baseline to apply a capex change to"} for n in no_base]})
    return "ok", (fc if PUBLISH_MODEL_FORECASTS else None)


LOG_HASH_FIELDS = ["series", "model", "calendar_quarter", "h", "origin_quarter", "p50", "p10", "p90", "logged_at", "method_version"]
# Forecast-log entries removed before any came due, and why. Shown with the scorecard.
VOIDED = [{"logged_before": "2026-12-02T03:00Z", "rows_retained": False,
           "reason": "Made from segment figures later found to be mislabelled at the source. Removed on 2 December 2026, "
                     "before any of the forecast quarters had been reported, so none was ever scored."}]


def _log_row_text(r) -> str:
    """One logged forecast as fixed text, so the same row always hashes the same after a CSV round trip."""
    def fmt(k):
        v = r[k]
        if k in ("p50", "p10", "p90"):
            return f"{float(v):.2f}"
        if k in ("calendar_quarter", "origin_quarter"):
            return pd.Timestamp(v).strftime("%Y-%m-%d")
        if k == "logged_at":
            return pd.Timestamp(v).strftime("%Y-%m-%dT%H:%M:%S")
        return str(int(v)) if k in ("h", "method_version") else str(v)
    return "|".join(fmt(k) for k in LOG_HASH_FIELDS)


def chain_log(log: pd.DataFrame) -> pd.DataFrame:
    """Give each logged forecast a hash that covers it and every row before it. Changing or removing
    an earlier row changes every later hash, so an edit shows up against any earlier copy of the head."""
    log = log.reset_index(drop=True).copy()
    prev, prevs, hashes = "", [], []
    for _, r in log.iterrows():
        h = hashlib.sha256((prev + "|" + _log_row_text(r)).encode()).hexdigest()
        prevs.append(prev)
        hashes.append(h)
        prev = h
    log["prev_hash"], log["row_hash"] = prevs, hashes
    return log


def verify_log_chain(log: pd.DataFrame) -> bool:
    """True when the stored hashes match the rows (or the log predates hashing)."""
    if "row_hash" not in log.columns or not len(log) or log["row_hash"].isna().all():
        return True
    return bool((chain_log(log.drop(columns=["row_hash", "prev_hash"]))["row_hash"].values == log["row_hash"].values).all())


def results_overdue(co: pd.DataFrame, releases: pd.DataFrame | None = None, today=None) -> dict[str, dict]:
    """Chip companies that have very likely reported a newer quarter than the warehouse holds.

    A forecast for a quarter whose results are already public is worse than no forecast, and a
    briefing written without those results misleads. With the pipeline's earnings-release table
    the test is exact (a release filed too long after the last period we hold must belong to a
    later quarter); without it, the company's own usual filing lag is used."""
    today = pd.Timestamp(today or pd.Timestamp.now(tz="UTC").tz_localize(None)).normalize()
    out = {}
    co = co[co["ticker"].isin(CHIP_TICKERS) & co["revenue"].notna()].copy()
    for c in ("period_end", "last_filed"):
        if c not in co.columns:
            return out
        co[c] = pd.to_datetime(co[c])
    for ticker, g in co.groupby("ticker"):
        g = g.sort_values("period_end")
        last_end = g["period_end"].iloc[-1]
        # last_filed moves later when a quarter is restated as a comparative, so the shortest
        # recent lag is the honest estimate of how fast this company files.
        lag = (g["last_filed"] - g["period_end"]).dt.days.tail(8).min()
        lag = int(min(max(lag if pd.notna(lag) else 45, 20), 75))
        expected_by = last_end + pd.Timedelta(days=91 + lag + 3)
        release = None
        if releases is not None and len(releases) and {"ticker", "filed"} <= set(releases.columns):
            later = pd.to_datetime(releases.loc[releases["ticker"] == ticker, "filed"])
            later = later[later > last_end + pd.Timedelta(days=60)]
            release = later.min() if len(later) else None
        if release is not None or today > expected_by:
            out[ticker] = {"ticker": ticker, "last_period_end": last_end.date().isoformat(),
                           "newer_results_expected_by": expected_by.date().isoformat(),
                           "newer_release_filed": release.date().isoformat() if release is not None else None}
    return out


PRESS_TOLERANCE_PCT = 1.0


def trusted_press_quarters(co: pd.DataFrame, releases: pd.DataFrame | None) -> pd.DataFrame:
    """Quarters known so far only from an earnings press release (8-K), ahead of the 10-Q.

    The release parser is trusted for a company only once its revenue figure has matched the
    later XBRL figure, within PRESS_TOLERANCE_PCT, on each of its last three checks (at least two),
    and the new figure is between half and double the previous quarter."""
    cols = ["ticker", "period_end", "calendar_quarter", "revenue", "revenue_yoy", "last_filed",
            "guide_low_usd", "guide_high_usd", "url"]
    need = {"ticker", "filed", "period_end", "calendar_quarter", "revenue_usd", "xbrl_revenue"}
    if releases is None or not len(releases) or not need <= set(releases.columns):
        return pd.DataFrame(columns=cols)
    r = releases[releases["ticker"].isin(CHIP_TICKERS) & releases["revenue_usd"].notna()].copy()
    for c in ("filed", "period_end", "calendar_quarter"):
        r[c] = pd.to_datetime(r[c])
    co = co[co["revenue"].notna()].assign(calendar_quarter=lambda d: pd.to_datetime(d["calendar_quarter"]))
    rows = []
    for ticker, g in r.groupby("ticker"):
        checked = g[g["xbrl_revenue"].notna()].sort_values("filed").tail(3)
        gap = (checked["revenue_usd"] / checked["xbrl_revenue"] - 1).abs() * 100
        if len(checked) < 2 or (gap > PRESS_TOLERANCE_PCT).any():
            continue
        known = co[co["ticker"] == ticker].sort_values("calendar_quarter")
        if known.empty:
            continue
        new = g[g["xbrl_revenue"].isna() & (g["calendar_quarter"] > known["calendar_quarter"].max())]
        new = new.sort_values("filed").groupby("calendar_quarter", as_index=False).tail(1).sort_values("calendar_quarter")
        prev = float(known["revenue"].iloc[-1])
        for _, n in new.iterrows():
            rev = float(n["revenue_usd"])
            if not 0.5 * prev <= rev <= 2 * prev:
                break
            ago = known.loc[known["calendar_quarter"] == n["calendar_quarter"] - pd.DateOffset(years=1), "revenue"]
            rows.append(dict(ticker=ticker, period_end=n["period_end"], calendar_quarter=n["calendar_quarter"],
                             revenue=rev, revenue_yoy=rev / float(ago.iloc[0]) - 1 if len(ago) and ago.iloc[0] else None,
                             last_filed=n["filed"], guide_low_usd=n.get("guide_low_usd"),
                             guide_high_usd=n.get("guide_high_usd"), url=n.get("url")))
            prev = rev
    return pd.DataFrame(rows, columns=cols)


def release_facts(press: pd.DataFrame) -> pd.DataFrame:
    """Briefing facts for the newest press-release quarter of each company."""
    rows = []
    for ticker, g in press.groupby("ticker"):
        n, k = g.sort_values("calendar_quarter").iloc[-1], ticker.lower()
        period, src = pd.Timestamp(n["calendar_quarter"]).date(), "sec_8k_press_release"
        filed = pd.Timestamp(n["last_filed"])
        rows += [briefing._fact(f"an_release_{k}_revenue", "reported_revenue_press_release", ticker, period, n["revenue"], "usd", src),
                 briefing._fact(f"an_release_{k}_revenue_yoy", "reported_revenue_yoy", ticker, period,
                                None if pd.isna(n["revenue_yoy"]) else n["revenue_yoy"] * 100, "pct", src),
                 briefing._fact(f"an_release_{k}_filed", "release_date", ticker, period, f"{filed:%B} {filed.day}, {filed.year}", "label", src),
                 briefing._fact(f"an_release_{k}_quarter_end", "fiscal_quarter_end", ticker, period,
                                f"{pd.Timestamp(n['period_end']):%B} {pd.Timestamp(n['period_end']).day}, {pd.Timestamp(n['period_end']).year}", "label", src)]
        lo, hi = n.get("guide_low_usd"), n.get("guide_high_usd")
        if pd.notna(lo) and pd.notna(hi):
            rows += [briefing._fact(f"an_release_{k}_guide_low", "next_quarter_revenue_guidance_low", ticker, period, lo, "usd", src),
                     briefing._fact(f"an_release_{k}_guide_high", "next_quarter_revenue_guidance_high", ticker, period, hi, "usd", src),
                     briefing._fact(f"an_release_{k}_guide_mid", "next_quarter_revenue_guidance_midpoint", ticker, period, (lo + hi) / 2, "usd", src)]
    df = pd.DataFrame(rows)
    return df[df["value"].notna()].reset_index(drop=True) if len(df) else df


def retract_outdated_briefings() -> list[str]:
    """Take down briefings written by a drafter older than MIN_PUBLISHED_VERSION."""
    out_dir = export.OUT / "briefings"
    gone = []
    for p in sorted(out_dir.glob("*.json")) if out_dir.exists() else []:
        try:
            doc = json.loads(p.read_text())
        except ValueError:
            continue
        if not doc.get("sample") and int(doc.get("drafter_version") or 0) < MIN_PUBLISHED_VERSION:
            p.unlink()
            gone.append(p.stem)
    return gone


def approved_news(month: str) -> list[dict]:
    """Kevin-approved, sourced event sentences for the month, from the curated events list (if present)."""
    try:
        from . import events as curated_events
        return curated_events.briefing_context(month)
    except ImportError:
        return []
    except Exception as e:   # a bad entry must not stop the briefing; it just goes without the sentence
        print(f"briefing: approved news unavailable ({e})")
        return []


def run_briefing(share, seg, prices_current, sq_stats, fc, sample: bool, overdue: dict | None = None,
                 press: pd.DataFrame | None = None, reported: set[str] | None = None,
                 tsmc: pd.DataFrame | None = None, events: pd.DataFrame | None = None,
                 expected_results: dict[str, str] | None = None, news: list[dict] | None = None,
                 stock: pd.DataFrame | None = None) -> dict:
    month = str(pd.to_datetime(share["month"]).max().date())[:7]
    retracted = [] if sample else retract_outdated_briefings()
    if overdue:
        # Newer results are public but not in our data: anything written now would miss the month's main event.
        export.write("facts", briefing.build_facts(share, prices_current, sq_stats, fc, seg))
        return {"month": month, "retracted": retracted,
                "status": "held: newer results are out for " + ", ".join(sorted(overdue)) + " than the data holds"}
    facts = briefing.build_facts(share, prices_current, sq_stats, fc, seg)
    if press is not None and len(press):
        facts = pd.concat([facts, release_facts(press)], ignore_index=True)
    pipeline_facts = export.PUBLIC / "facts.json"
    if pipeline_facts.exists():
        pf = json.loads(pipeline_facts.read_text())
        pf = pd.DataFrame(pf["data"] if isinstance(pf, dict) else pf)
        cols = ["fact_id", "metric", "entity", "period", "value", "unit", "source"]
        pf = pf[pf["value"].notna()]
        facts = pd.concat([pf[[c for c in cols if c in pf.columns]], facts], ignore_index=True)
    month_returns = briefing.month_return_facts(stock, month)   # the calendar month, not the trailing 30 days
    if len(month_returns):
        facts = pd.concat([facts, month_returns], ignore_index=True)
    extra = [briefing.relative_return_facts(facts), briefing.watch_facts(month, expected_results)]
    if tsmc is not None and len(tsmc):
        extra.append(briefing.tsmc_facts(tsmc))
    if events is not None and len(events):
        extra.append(briefing.event_facts(events, month, CHIP_TICKERS))
    if news is None and not sample:
        news = approved_news(month)
    if news:
        extra.append(briefing.news_facts(news, CHIP_TICKERS))
    mem = export.OUT / "memory_squeeze.json"   # written earlier in the same run by the memory section
    if mem.exists():
        extra.append(briefing.memory_facts((json.loads(mem.read_text()) or {}).get("headline")))
    extra = [x for x in extra if len(x)]
    if extra:
        facts = pd.concat([facts, *extra], ignore_index=True)
    fresh = set(press.loc[pd.to_datetime(press["last_filed"]) >= pd.Timestamp(month + "-01"), "ticker"]) if press is not None and len(press) else set()
    facts = briefing.tag_cadence(facts, month, fresh | set(reported or ()))
    anomalies = briefing.detect_anomalies(share, prices_current, None)

    out_dir = export.OUT / "briefings"
    published = {p.stem for p in out_dir.glob("*.json")} if out_dir.exists() else set()
    status = {"month": month, "anomalies": len(anomalies), "retracted": retracted}
    mode = "auto" if sample else briefing.MODE
    status["mode"] = mode
    # A saved draft is rewritten when the prompt changes or a company reports; otherwise at most weekly,
    # so daily price moves don't trigger a new model call on every run.
    # ... or when an approved event sentence is added or changed.
    rel = facts[facts["fact_id"].astype(str).str.startswith(("an_release_", "an_news_"))].sort_values("fact_id")
    fingerprint = hashlib.sha256(rel[["fact_id", "period", "value"]].astype(str).to_json(orient="records").encode()).hexdigest()[:16]
    draft_path = export.STATE / "briefing_drafts" / f"{month}.json"
    saved = json.loads(draft_path.read_text()) if draft_path.exists() else {}
    use_llm_now = bool(llm_auth.available())
    # Hard ceiling on model spend per calendar month, whatever the drafter version: the per-version
    # attempt cap resets on every prompt change, so it cannot bound spend on its own.
    spent = 0.0 if sample else briefing_spend_this_month()
    over_budget = use_llm_now and spent >= briefing.MONTHLY_BUDGET_USD
    if over_budget:
        use_llm_now = False
        status["budget"] = {"exceeded": True, "spent_usd": spent, "ceiling_usd": briefing.MONTHLY_BUDGET_USD}
        print(f"::warning title=Briefing budget reached::model calls are paused for the rest of the month: "
              f"${spent:.2f} spent against a ${briefing.MONTHLY_BUDGET_USD:.2f} ceiling")
    if month in published:
        status["status"] = "already published"
    elif mode == "draft" and saved and over_budget:
        # Keep the last model-written draft, even from an older prompt, over replacing it with the template.
        status["status"] = "draft ready for review"
        status["skeptic"] = saved.get("checks", {}).get("skeptic", {}).get("verdict")
    elif mode == "draft" and saved.get("drafter_version") == briefing.DRAFTER_VERSION \
            and (saved.get("facts_fingerprint") == fingerprint or not use_llm_now) \
            and pd.Timestamp.now(tz="UTC") - pd.Timestamp(saved.get("drafted_at", "2000-01-01T00:00+00:00")) < pd.Timedelta(days=7):
        status["status"] = "draft ready for review"
        status["skeptic"] = saved.get("checks", {}).get("skeptic", {}).get("verdict")
        if saved.get("usage"):   # no model call this run: report what the saved draft cost
            status["saved_draft_usage"] = {"drafted_at": saved.get("drafted_at"), **saved["usage"]}
    else:
        held_path = export.STATE / f"briefing_held_{month}.json"
        held = json.loads(held_path.read_text()) if held_path.exists() else {}
        if held.get("drafter_version") != briefing.DRAFTER_VERSION:
            held = {}  # the prompt or checker changed since the last attempt: start again
        attempts = int(held.get("attempts", 0))
        last = pd.Timestamp(held["last_attempt"]) if held.get("last_attempt") else None
        use_llm = bool(llm_auth.available()) and not over_budget
        passes: dict[str, dict] = {}   # tokens and cost of each model call this run: draft, correction, skeptic
        if use_llm and attempts >= briefing.MAX_AI_ATTEMPTS:
            use_llm = False  # the AI draft failed its checks too often: publish the plain version
        elif use_llm and last is not None and pd.Timestamp.now(tz="UTC") - last < pd.Timedelta(hours=briefing.RETRY_AFTER_HOURS):
            status.update(status="held for review", problems=held.get("problems", []), attempts=attempts)
            export.write("facts", facts)
            return status
        try:
            draft = (briefing.draft_with_claude if use_llm else briefing.draft_template)(facts, anomalies, month)
            for k in ("auth", "usage"):
                if f"_{k}" in draft:
                    status[k] = draft.pop(f"_{k}")
            if "usage" in status:
                passes["draft"] = dict(status["usage"])
            result = briefing.check(draft, facts)
            if use_llm and not result.ok:  # one chance to fix what the checker found
                status["first_draft_problems"] = result.problems
                # The model saying "fell" about a figure the data shows rising can mean the data is wrong
                # (it has been). Keep a record for a human instead of only making the words agree.
                disputes = [p for p in result.problems if p.startswith("direction word")]
                if disputes:
                    status["data_disputes"] = disputes
                    export.STATE.mkdir(parents=True, exist_ok=True)
                    with open(export.STATE / "briefing_data_disputes.jsonl", "a") as fh:
                        fh.write(json.dumps({"month": month, "at": pd.Timestamp.now(tz="UTC").isoformat(timespec="minutes"),
                                             "disputes": disputes}) + "\n")
                draft = briefing.draft_with_claude(facts, anomalies, month, previous=draft, problems=result.problems)
                draft.pop("_auth", None)
                passes["correction"] = draft.pop("_usage", {})
                for k, v in passes["correction"].items():
                    status["usage"][k] = round(status["usage"].get(k, 0) + v, 4)
                result = briefing.check(draft, facts)
        except Exception as e:  # malformed model output counts as a failed check
            draft, result = {}, briefing.CheckResult(ok=False, problems=[f"draft failed: {e}"])
            _add_failed_call(status, passes, "correction_failed" if "draft" in passes else "draft_failed", e)
        status.update(drafted_by=briefing.MODEL if use_llm else "template", problems=result.problems)
        blockers = []
        if result.ok:
            doc = {"month": month, **briefing.render(draft, facts), "anomalies": briefing.public_anomalies(anomalies),
                   "event_sources": [{"fact_id": r["fact_id"], "date": str(r["period"]), "source": r["source"], "url": r.get("url")}
                                     for r in facts[facts["fact_id"].astype(str).str.startswith("an_news_")].to_dict(orient="records")],
                   "drafted_by": status["drafted_by"], "sample": sample, "drafter_version": briefing.DRAFTER_VERSION,
                   "published_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="minutes"),
                   "checks": {"numbers_verified": result.numbers_verified, "problems": [],
                              "corrected_after_check": status.get("first_draft_problems", [])}}
            if use_llm:  # an independent second read, looking for overclaiming the fact check cannot see
                try:
                    critique = briefing.critique_with_claude(doc, facts, month)
                    passes["skeptic"] = critique.pop("_usage", {})
                    for k, v in passes["skeptic"].items():
                        status.setdefault("usage", {})[k] = round(status.get("usage", {}).get(k, 0) + v, 4)
                except Exception as e:
                    critique = {"verdict": "unavailable", "issues": [], "summary": f"skeptic pass failed: {e}"}
                    _add_failed_call(status, passes, "skeptic_failed", e)
                doc["checks"]["skeptic"] = critique
                status["skeptic"] = critique["verdict"]
                blockers = [f"skeptic: {i.get('problem', '')} ({i.get('quote', '')})"
                            for i in critique["issues"] if i.get("severity") == "blocker"]
                if critique["verdict"] == "unavailable" and mode == "auto":
                    blockers = [critique["summary"]]  # in auto the skeptic is a hard gate
        passes = {k: v for k, v in passes.items() if v}
        if passes:
            status["usage_by_pass"] = passes
            if result.ok:
                doc["usage"] = {"total": status.get("usage", {}), "by_pass": passes}
            if not sample:
                record_briefing_spend(month, briefing.MODEL, status.get("usage", {}), passes)
        if result.ok and mode == "draft":
            # Tuning phase: the draft and its critique are saved for review, not published.
            doc["facts_fingerprint"] = fingerprint
            del doc["published_at"]
            doc["drafted_at"] = pd.Timestamp.now(tz="UTC").isoformat(timespec="minutes")
            draft_path.parent.mkdir(parents=True, exist_ok=True)
            draft_path.write_text(json.dumps(export._clean(doc), default=str, indent=1, allow_nan=False))
            status["status"] = "draft ready for review"
        elif result.ok and not blockers:
            export.write(f"briefings/{month}", doc)
            status["status"] = "published"
        else:
            status["problems"] = result.problems + blockers
            export.STATE.mkdir(parents=True, exist_ok=True)
            held_path.write_text(json.dumps(
                {"draft": draft, "problems": status["problems"], "attempts": attempts + 1,
                 "drafter_version": briefing.DRAFTER_VERSION,
                 "last_attempt": pd.Timestamp.now(tz="UTC").isoformat(timespec="minutes")}, default=str, indent=1))
            status["attempts"] = attempts + 1
            status["status"] = "held for review"
    export.write("facts", facts)
    if not sample:
        status["spend_to_date"] = briefing_spend_to_date()
        status["spend_this_month_usd"] = briefing_spend_this_month()
        status["monthly_ceiling_usd"] = briefing.MONTHLY_BUDGET_USD
    return status


def _add_failed_call(status: dict, passes: dict, name: str, error: Exception) -> None:
    """A call that was billed and then failed still counts toward the month's spend."""
    usage = getattr(error, "usage", None)
    if not usage:
        return
    passes[name] = dict(usage)
    for k, v in usage.items():
        status.setdefault("usage", {})[k] = round(status.get("usage", {}).get(k, 0) + v, 4)


SPEND_LOG = "briefing_spend.jsonl"


def record_briefing_spend(month: str, model: str, total: dict, passes: dict) -> None:
    """Append one line per run that called the model, so spend can be added up exactly later."""
    export.STATE.mkdir(parents=True, exist_ok=True)
    with open(export.STATE / SPEND_LOG, "a") as fh:
        fh.write(json.dumps({"at": pd.Timestamp.now(tz="UTC").isoformat(timespec="minutes"), "month": month, "model": model,
                             "drafter_version": briefing.DRAFTER_VERSION, "total": total, "by_pass": passes}) + "\n")


def briefing_spend_this_month(now: pd.Timestamp | None = None) -> float:
    """Estimated dollars spent on model calls in the current calendar month (UTC), from the ledger."""
    path = export.STATE / SPEND_LOG
    month = f"{(now or pd.Timestamp.now(tz='UTC')):%Y-%m}"
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []
    return round(sum(float(r["total"].get("cost_usd", 0) or 0) for r in rows if str(r.get("at", "")).startswith(month)), 4)


def briefing_spend_to_date() -> dict:
    """Every model call the briefing has made since the log began, summed. Cost is an estimate from list prices."""
    path = export.STATE / SPEND_LOG
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []
    out = {"runs_with_model_calls": len(rows), "since": rows[0]["at"] if rows else None}
    for k in ("input_tokens", "output_tokens", "cost_usd"):
        out[k] = round(sum(float(r["total"].get(k, 0) or 0) for r in rows), 4)
    return out


# Months where the Steam survey itself misreported (found by the accuracy audit); left out of the share model.
STEAM_GLITCH_MONTHS = {"2026-02", "2026-09"}
# Companies whose segment history still mixes reporting bases; totals are fine, segment forecasts wait.
UNRELIABLE_SEGMENT_HISTORY = {"INTC"}
COMBINED_GROUPS = {"edge": {"gaming"}, "client_gaming": {"client", "gaming"}}
# Lines that can legitimately push the segment sum above reported revenue (Intel Foundry is mostly
# sales to Intel itself, eliminated on consolidation), so they are left out of the sum check.
INTERSEGMENT_GROUPS = {"other"}
# Briefings written before version 3 could forecast a quarter that had already been reported.
MIN_PUBLISHED_VERSION = 3
FORECAST_LOG_VALID_FROM = pd.Timestamp("2026-12-02 03:00")  # UTC
SEGMENT_SUM_TOLERANCE = 0.05


def segment_sum_check(seg: pd.DataFrame, co: pd.DataFrame, quarters: int = 8) -> list[dict]:
    """Quarters where a company's segments add up to more than its reported revenue.

    That cannot be true, so it means a subtotal or a mislabelled member got in. Segments that
    add up to less than the total are normal (not every line is mapped), so only overshoot counts.
    """
    seg = seg[~seg["segment"].isin(INTERSEGMENT_GROUPS)]
    s = seg.assign(calendar_quarter=pd.to_datetime(seg["calendar_quarter"])).groupby(
        ["ticker", "calendar_quarter"], as_index=False)["revenue"].sum().rename(columns={"revenue": "segments"})
    t = co[co["revenue"].notna()].assign(calendar_quarter=pd.to_datetime(co["calendar_quarter"]))[
        ["ticker", "calendar_quarter", "revenue"]].rename(columns={"revenue": "total"})
    m = s.merge(t, on=["ticker", "calendar_quarter"]).sort_values("calendar_quarter")
    m = m.groupby("ticker").tail(quarters)
    bad = m[m["segments"] > m["total"] * (1 + SEGMENT_SUM_TOLERANCE)]
    return [{"ticker": r.ticker, "quarter": str(r.calendar_quarter.date()),
             "segments_over_total_pct": round((r.segments / r.total - 1) * 100, 1)} for r in bad.itertuples()]


FORECAST_GROUPS = {"data_center", "gaming", "client"}
# data_center_detail and subtotal rows are sums of other rows, so including them would double count.
EXCLUDED_GROUPS = {"reportable_segment", "legacy", "unmapped", "data_center_detail", "subtotal"}
CHIP_TICKERS = {"NVDA", "AMD", "INTC"}
# Old segment bases (transform/seeds/segment_rules.csv, group "legacy") shown under their own names in
# quarters that have no current-basis split. Never mixed with current segments in the same quarter.
LEGACY_KEYS = {"Computing and Graphics (legacy)": "legacy_cg",
               "Enterprise Embedded and Semi-Custom (legacy)": "legacy_eesc"}


def normalize_segments(seg: pd.DataFrame, with_legacy: bool = False) -> pd.DataFrame:
    """One row per chip company, quarter and comparable business line (segment_group).

    Drops overlapping reportable-segment and legacy rows so nothing is double counted.
    """
    seg = seg.copy()
    if "segment_group" not in seg.columns:  # sample warehouse
        seg["segment_group"] = seg["segment"]
    seg = seg[seg["ticker"].isin(CHIP_TICKERS)]
    # A quarter reported only on an older segment basis keeps that basis under its own names,
    # instead of losing those segments and understating the company (AMD before Q2 2021).
    legacy = seg[(seg["segment_group"] == "legacy") & seg["segment"].isin(LEGACY_KEYS)]
    legacy = legacy.assign(segment_group=legacy["segment"].map(LEGACY_KEYS))
    seg = seg[~seg["segment_group"].isin(EXCLUDED_GROUPS)]
    current = seg[["ticker", "calendar_quarter"]].drop_duplicates().assign(_cur=True)
    legacy = legacy.merge(current, on=["ticker", "calendar_quarter"], how="left")
    if with_legacy:  # only for the earnings chart's export; models and the briefing use current segments only
        seg = pd.concat([seg, legacy[legacy["_cur"].isna()].drop(columns="_cur")], ignore_index=True)
    if "axis_kind" in seg.columns:
        # The same segment can be reported on two XBRL axes. Keep one row, preferring the product axis.
        seg = (seg.sort_values("axis_kind").drop_duplicates(["ticker", "segment", "calendar_quarter"], keep="first"))
    # Growth comes from the warehouse's revenue_yoy, which is computed within one
    # filing's segment definitions (gmm/verify.py checks it). Recomputing it here
    # from summed revenue would compare across segment recasts (the Intel bug).
    # A group's growth is sum(revenue) / sum(year-ago revenue on the same basis).
    seg = seg.assign(_prior=seg["revenue"] / (1 + seg["revenue_yoy"]),
                     _missing=seg["revenue"].isna() | seg["revenue_yoy"].isna())
    extra = {"period_end": ("period_end", "max")} if "period_end" in seg.columns else {}   # the company's own quarter end
    out = seg.groupby(["ticker", "calendar_quarter", "segment_group"], as_index=False).agg(
        revenue=("revenue", lambda x: x.sum(min_count=1)), _prior=("_prior", "sum"), _missing=("_missing", "any"), **extra)
    # Companies regroup segments over time, and restated filings report the old and new grouping for the
    # same quarter. Where a combined line and one of its parts both exist, keep the parts.
    for combined, parts in COMBINED_GROUPS.items():
        has_part = out[out["segment_group"].isin(parts)][["ticker", "calendar_quarter"]].drop_duplicates().assign(_p=True)
        out = out.merge(has_part, on=["ticker", "calendar_quarter"], how="left")
        out = out[~((out["segment_group"] == combined) & out["_p"].eq(True))].drop(columns="_p")
    out = out.rename(columns={"segment_group": "segment"}).sort_values(["ticker", "segment", "calendar_quarter"])
    out["calendar_quarter"] = pd.to_datetime(out["calendar_quarter"])
    ok = ~out["_missing"] & (out["_prior"] > 0)
    out["revenue_yoy"] = (out["revenue"] / out["_prior"] - 1).where(ok)
    return out.drop(columns=["_prior", "_missing"]).dropna(subset=["revenue"])


def nvda_dc_share(seg: pd.DataFrame, co: pd.DataFrame) -> pd.DataFrame:
    """NVIDIA data-center revenue as a share of company revenue, by quarter.

    Uses reported company revenue as the denominator, not the sum of segments,
    because NVIDIA has regrouped its other segments over time.
    """
    dc = seg[(seg["ticker"] == "NVDA") & (seg["segment"] == "data_center")][["calendar_quarter", "revenue"]]
    tot = co[(co["ticker"] == "NVDA") & co["revenue"].notna()][["calendar_quarter", "revenue"]]
    dc = dc.assign(calendar_quarter=pd.to_datetime(dc["calendar_quarter"])).rename(columns={"revenue": "dc_revenue"})
    tot = tot.assign(calendar_quarter=pd.to_datetime(tot["calendar_quarter"])).rename(columns={"revenue": "total_revenue"})
    out = dc.merge(tot, on="calendar_quarter").sort_values("calendar_quarter")
    out["dc_share_pct"] = (out["dc_revenue"] / out["total_revenue"] * 100).round(1)
    return out[(out["dc_share_pct"] > 0) & (out["dc_share_pct"] <= 100)]


def glitch_months(share: pd.DataFrame) -> set[str]:
    """Months where the Steam survey itself was off. Prefer the pipeline's flag, else the known list."""
    if "is_survey_anomaly" in share.columns:
        flagged = share.loc[share["is_survey_anomaly"].fillna(False).astype(bool), "month"]
        return {pd.Timestamp(m).strftime("%Y-%m") for m in flagged}
    return set(STEAM_GLITCH_MONTHS)


def held_sections(path: Path | None = None) -> dict[str, str]:
    """Sections the accuracy check is holding back, from public/v1/verification.json.

    A missing or unreadable file means nothing is held."""
    path = path or export.PUBLIC / "verification.json"
    try:
        sections = json.loads(path.read_text()).get("sections", {})
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    for name, v in sections.items() if isinstance(sections, dict) else []:
        if isinstance(v, dict) and str(v.get("status", "ok")).lower() not in ("ok", "verified", "pass"):
            since = f" since {v['since']}" if v.get("since") else ""
            out[name] = f"held: {v.get('reason') or 'failed verification'}{since}"
    return out


def expected_results(co: pd.DataFrame) -> dict[str, str]:
    """When each chip company's next quarterly results are likely out, from its own past timing."""
    out = {}
    co = co[co["ticker"].isin(CHIP_TICKERS) & co["revenue"].notna()].copy()
    if not {"period_end", "last_filed"} <= set(co.columns):
        return out
    for c in ("period_end", "last_filed"):
        co[c] = pd.to_datetime(co[c])
    for ticker, g in co.groupby("ticker"):
        g = g.sort_values("period_end")
        lag = (g["last_filed"] - g["period_end"]).dt.days.tail(8).min()
        lag = int(min(max(lag if pd.notna(lag) else 45, 20), 75))
        out[ticker] = (g["period_end"].iloc[-1] + pd.Timedelta(days=91 + lag)).date().isoformat()
    return out


def reported_since(co: pd.DataFrame, share: pd.DataFrame) -> set[str]:
    """Chip companies whose latest quarter was filed during or after the latest survey month."""
    if "last_filed" not in co.columns:
        return set()
    start = pd.to_datetime(share["month"]).max().replace(day=1)
    co = co[co["ticker"].isin(CHIP_TICKERS) & co["revenue"].notna()].assign(
        calendar_quarter=lambda d: pd.to_datetime(d["calendar_quarter"]), last_filed=lambda d: pd.to_datetime(d["last_filed"]))
    last = co.sort_values("calendar_quarter").groupby("ticker").tail(1)
    return set(last.loc[last["last_filed"] >= start, "ticker"])


def company_totals(co: pd.DataFrame) -> pd.DataFrame:
    co = co[co["ticker"].isin(CHIP_TICKERS) & co["revenue"].notna()]
    return co.assign(segment="total")[["ticker", "calendar_quarter", "segment", "revenue", "revenue_yoy"]]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="use warehouse/sample.duckdb (synthetic data)")
    args = ap.parse_args(argv)
    if args.sample:
        from . import fixtures
        wh = Warehouse(fixtures.build())
    else:
        wh = Warehouse()

    meta = {"refreshed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
            "sample": args.sample, "sections": {}}
    failed = []
    state: dict = {"current": None, "sq_stats": None}

    def section(name):
        def wrap(fn):
            try:
                meta["sections"][name] = fn() or "ok"
            except Exception as e:  # one broken section must not take the others down
                traceback.print_exc()
                meta["sections"][name] = f"error: {type(e).__name__}: {e}"
                failed.append(name)
        return wrap

    share = wh.read("fct_gpu_share_monthly")
    seg_raw = wh.read("fct_segment_revenue_quarterly")
    seg = normalize_segments(seg_raw)
    capex = wh.read("fct_hyperscaler_capex_quarterly")

    @section("share")
    def _():
        export.write("share_vendor", share[["month", "vendor", "share_pct", "mom_change_pp", "yoy_change_pp"]])
        if wh.has("fct_gpu_model_share_monthly"):
            ms = wh.read("fct_gpu_model_share_monthly").rename(columns={"share_rank": "rank"})
            export.write("share_models", ms[ms["month"] == ms["month"].max()].sort_values("rank").head(20)
                         [["rank", "gpu_model", "vendor", "share_pct"]])

    if wh.has("fct_tsmc_revenue_monthly"):
        @section("tsmc")
        def _():
            t = wh.read("fct_tsmc_revenue_monthly")
            export.write("tsmc_monthly", {
                "series": t[[c for c in ("month", "revenue_ntd_m", "yoy_pct", "mom_pct", "basis") if c in t.columns]],
                "note": "TSMC's own monthly revenue, in millions of New Taiwan dollars. Tested against NVIDIA's and AMD's "
                        "quarterly revenue growth: no usable relationship for NVIDIA, a modest same-quarter one for AMD. "
                        "Shown as a series in its own right, not as a predictor."})

    @section("revenue")
    def _():
        shown = normalize_segments(seg_raw, with_legacy=True)
        export.write("segment_revenue", shown[["ticker", "calendar_quarter", "segment", "revenue", "revenue_yoy"]])
        if wh.has("fct_company_quarterly"):
            export.write("nvda_dc_share", nvda_dc_share(seg, wh.read("fct_company_quarterly")))
        export.write("hyperscaler_capex", capex[["calendar_quarter", "ticker", "capex", "capex_yoy"]])

    for name in RETIRED_OUTPUTS:
        (export.OUT / f"{name}.json").unlink(missing_ok=True)

    @section("prices")
    def _():
        if not args.sample and not keepa_publishable():
            meta["sections"].update(squeeze="needs price data")
            for name in PRICE_OUTPUTS:  # nothing Keepa-derived stays public once publishing is off
                (export.OUT / f"{name}.json").unlink(missing_ok=True)
            return "price publishing is off"
        raw = wh.read(PRICES_TABLE) if wh.has(PRICES_TABLE) else pd.DataFrame()
        if raw.empty:
            meta["sections"].update(squeeze="needs price data")
            return "no price data yet"
        state["current"], weekly = prices.price_signals(raw)
        export.write("prices_current", state["current"])
        export.write("prices_weekly", weekly)
        state["prem"] = prices.monthly_premium(raw)
        export.write("price_premium_monthly", state["prem"])
        state["matched_prem"] = prices.matched_premium(raw)   # like-for-like basket, for the squeeze test

    if "prem" in state:
        @section("squeeze")
        def _():
            co = wh.read("fct_company_quarterly") if wh.has("fct_company_quarterly") else None
            dc = nvda_dc_share(seg, co) if co is not None else None
            sq_df, state["sq_stats"] = squeeze.squeeze_index(seg, state["matched_prem"], dc)
            # Data-center share is quarterly: the published monthly series carries prices only, and the
            # comparison is published by quarter, so no quarterly figure is spread across months.
            export.write("squeeze", {"series": sq_df[["month", "premium_pct", "segment"]].round(2), "quarterly": squeeze.quarterly_levels(sq_df),
                                     "stats": state["sq_stats"]})


    @section("memory")
    def _():
        # The memory squeeze. SEC parts always publish; Keepa-derived parts only while Keepa may be shown.
        live = args.sample or keepa_publishable()
        read = lambda t: wh.read(t) if wh.has(t) else pd.DataFrame()  # noqa: E731
        out = memory.build(read("fct_micron_dram_asp"), seg_raw, read("fct_retail_control_prices_daily") if live else None,
                           read(PRICES_TABLE) if live else None)
        export.write("memory_squeeze", out)
        if out["dram_index"] is None or len(out["dram_index"]) == 0:
            return "no Micron DRAM statements yet"
        return "ok" if live else "Micron only (price publishing is off)"

    @section("bottleneck")
    def _():
        # Where the bottleneck is: margins, Micron DRAM price vs volume, NVIDIA's major customers. SEC filings only.
        read = lambda t: wh.read(t) if wh.has(t) else None  # noqa: E731
        out = bottleneck.build(read("fct_company_quarterly"), read("fct_micron_dram_asp"), read("fct_nvda_customer_concentration"))
        export.write("bottleneck", out)
        missing = [k for k in ("margins", "dram_price_volume", "customers") if out[k] is None or len(out[k]) == 0]
        return f"waiting on {', '.join(missing)}" if missing else "ok"

    suspect = set()
    if wh.has("fct_company_quarterly"):
        meta["data_checks"] = {"segments_exceed_company_revenue": segment_sum_check(seg, wh.read("fct_company_quarterly"))}
        suspect = {d["ticker"] for d in meta["data_checks"]["segments_exceed_company_revenue"]}
        if suspect:
            print("data check: segments exceed company revenue for", sorted(suspect), "- their segment forecasts are skipped")

    overdue, press, co_ext = {}, None, None
    if wh.has("fct_company_quarterly"):
        co_ext = wh.read("fct_company_quarterly")
    if co_ext is not None and not args.sample:
        releases = wh.read("fct_earnings_releases") if wh.has("fct_earnings_releases") else None
        # Segment figures only arrive with the 10-Q, so segment forecasts pause on the filed data alone.
        overdue_segments = results_overdue(co_ext, releases)
        # Company totals and the briefing can use a quarter known from the earnings press release.
        press = trusted_press_quarters(co_ext, releases)
        if len(press):
            co_ext = pd.concat([co_ext, press.drop(columns=["guide_low_usd", "guide_high_usd", "url"])], ignore_index=True)
        overdue = results_overdue(co_ext, releases)
        checks = meta.setdefault("data_checks", {})
        checks["results_out_not_ingested"] = list(overdue.values())
        checks["segments_waiting_on_10q"] = sorted(set(overdue_segments) - set(overdue))
        checks["press_release_quarters"] = [
            {"ticker": r.ticker, "calendar_quarter": pd.Timestamp(r.calendar_quarter).date().isoformat(),
             "filed": pd.Timestamp(r.last_filed).date().isoformat(), "url": r.url} for r in press.itertuples()]
        if overdue:
            print("data check: newer results are public but not ingested for", sorted(overdue),
                  "- their forecasts and the briefing are paused")
    else:
        overdue_segments = {}

    @section("forecasts")
    def _():
        # Don't forecast, or log to the public scorecard, segment series that fail the sum check.
        skip = suspect | (set() if args.sample else UNRELIABLE_SEGMENT_HISTORY)
        series = seg[seg["segment"].isin(FORECAST_GROUPS) & ~seg["ticker"].isin(skip)]
        # Never forecast a quarter the company has already reported.
        series = series[~series["ticker"].isin(overdue_segments)]
        if co_ext is not None:
            totals = company_totals(co_ext)
            series = pd.concat([series, totals[~totals["ticker"].isin(overdue)]], ignore_index=True)
        guidance = None
        if co_ext is not None and not args.sample and wh.has("fct_earnings_releases"):
            guidance = forecast.guidance_scores(co_ext, wh.read("fct_earnings_releases"))
        res = run_forecasts(series, capex, guidance, require_guidance=not args.sample)
        if isinstance(res, tuple):
            res, state["fc"] = res
        return res

    if not args.sample:
        @section("news")
        def _():
            status = news.run()
            meta["claude_usage"] = {**meta.get("claude_usage", {}), "news": news.LAST_RUN}
            return status

        @section("events")
        def _():
            return events.run(wh.read("fct_stock_daily"))

    held = held_sections()

    @section("briefing")
    def _():
        if held:  # never draft a public briefing on numbers the accuracy check is holding back
            return "held: waiting on verification of " + ", ".join(sorted(held))
        meta["briefing"] = run_briefing(share, seg, state["current"], state["sq_stats"], state.get("fc"), args.sample, overdue, press,
                                        reported_since(co_ext, share) if co_ext is not None else None,
                                        tsmc=wh.read("fct_tsmc_revenue_monthly") if wh.has("fct_tsmc_revenue_monthly") else None,
                                        events=wh.read("fct_corporate_events") if wh.has("fct_corporate_events") else None,
                                        expected_results=expected_results(co_ext) if co_ext is not None else None,
                                        stock=wh.read("fct_stock_daily") if wh.has("fct_stock_daily") else None)
        return meta["briefing"]["status"]

    # The home page's "What changed" note (analytics/recap.py): monthly and after earnings, same gates as
    # the briefing, same spend ceiling. On any failure the last good note stays up.
    @section("recap")
    def _():
        fp = export.OUT / "facts.json"
        if fp.exists() and not args.sample:   # a note citing a withdrawn figure comes down even while held
            rows = json.loads(fp.read_text())
            recap.withdraw_stale(pd.DataFrame(rows["data"] if isinstance(rows, dict) else rows))
        if held:
            return "held: waiting on verification of " + ", ".join(sorted(held))
        if overdue:
            return "held: newer results are out for " + ", ".join(sorted(overdue)) + " than the data holds"
        fp = export.OUT / "facts.json"
        if not fp.exists():
            return "held: no fact table this run"
        rows = json.loads(fp.read_text())
        facts = pd.DataFrame(rows["data"] if isinstance(rows, dict) else rows)
        month = str(pd.to_datetime(share["month"]).max().date())[:7]
        meta["recap"] = recap.run(facts, month, 0.0 if args.sample else briefing_spend_this_month(),
                                  record_briefing_spend, sample=args.sample)
        return meta["recap"]["status"]

    meta["sections"].update(held)

    if not args.sample and llm_auth.available():
        meta["claude_sign_in"] = llm_auth.probe(briefing.MODEL)

    if wh.has("pipeline_source_status"):
        export.write("source_status", wh.read("pipeline_source_status")[["source", "status", "last_success_at"]])
    export.write("meta", meta)
    print("analytics:", meta["sections"])
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
