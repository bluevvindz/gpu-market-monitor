"""Command line entry point: `python -m gmm <command>`.

  run        ingest due sources -> load -> dbt build -> (gate) -> export -> report
  ingest     only ingest (respects cadence unless --force)
  load       load raw Parquet into the warehouse raw schema
  transform  dbt build
  export     write data/public/v1 from the marts

Exit code is non-zero only when the run FAILED: the publish gate blocked
(dbt errors) or a critical source failed. Degraded runs (a non-critical
source failed or a source went stale) exit 0 but are flagged in
data/run_report.json, which the workflow turns into a GitHub issue.
"""
from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import sys
import traceback

from gmm.core import Http, SourceResult, State, data_dir, load_sources_config, log, move_private_tables, utcnow

ORDER = ["edgar_companyfacts", "edgar_segments", "prices", "bls", "steam_survey",
         "steam_survey_backfill", "steam_players", "tsmc_revenue", "earnings_releases", "corporate_events", "micron_dram", "nvda_customers", "census_trade",
         "keepa", "news", "news_search"]


def make_http(offline: bool):
    if offline:
        from gmm.testing import FixtureHttp
        return FixtureHttp()
    return Http()


def missing_secret(c: dict) -> str | None:
    """Name of the env var a source needs but doesn't have (e.g. a paid key not added yet)."""
    env = c.get("requires_env")
    return env if env and not os.environ.get(env) else None


def ingest(only: list[str] | None, force: bool, offline: bool) -> dict:
    move_private_tables()  # before anything reads or writes raw tables
    cfg, state = load_sources_config(), State()
    http = make_http(offline)
    results = {}
    for name in ORDER:
        c = cfg.get(name, {})
        if only and name not in only:
            continue
        if not c.get("enabled") and not (only and force):
            results[name] = {"status": "disabled"}
            continue
        if name == "keepa" and c.get("terminated_on"):
            results[name] = {"status": "archived", "terminated_on": str(c["terminated_on"])}
            continue
        if missing_secret(c):
            # Waiting for a secret is a setup state, not a failure: no alert.
            results[name] = {"status": "waiting_for_secret", "secret": missing_secret(c)}
            continue
        since = state.hours_since_success(name)
        if not force and since is not None and since < float(c.get("cadence_hours", 0)):
            results[name] = {"status": "not_due", "hours_since_success": round(since, 2)}
            continue
        s = state.source(name)
        s["last_attempt_at"] = utcnow().isoformat()
        try:
            mod = importlib.import_module(f"gmm.sources.{name}")
            res: SourceResult = mod.run(c, http)
            s.update({"status": "ok", "last_success_at": utcnow().isoformat(), "rows": res.rows,
                      "consecutive_failures": 0, "last_error": None, "detail": res.detail})
            if res.last_data_date:
                s["last_data_date"] = res.last_data_date
            results[name] = {"status": "ok", "rows": res.rows, "detail": res.detail}
            log.info("%s: ok (%s rows) %s", name, res.rows, json.dumps(res.detail, default=str)[:3000])
        except Exception as e:  # isolate: one source failing never stops the others
            s.update({"status": "failed", "last_error": f"{type(e).__name__}: {e}"[:1000],
                      "consecutive_failures": int(s.get("consecutive_failures", 0)) + 1})
            results[name] = {"status": "failed", "error": s["last_error"], "critical": bool(c.get("critical"))}
            log.error("%s: FAILED %s\n%s", name, e, traceback.format_exc(limit=3))
        state.save()
    return results


def stale_sources() -> list[dict]:
    cfg, state = load_sources_config(), State()
    out = []
    for name, c in cfg.items():
        limit = float(c.get("stale_after_hours") or 0)
        if not c.get("enabled") or limit <= 0 or missing_secret(c) or c.get("terminated_on"):
            continue
        h = state.hours_since_success(name)
        if h is None or h > limit:
            out.append({"source": name, "hours_since_success": None if h is None else round(h, 1),
                        "stale_after_hours": limit, "last_error": state.source(name).get("last_error")})
    return out


def catalog_gaps() -> dict:
    """New GPUs missing from the catalog, and catalog GPUs Keepa found no listings for."""
    from gmm.core import private_dir, read_csv_config
    from gmm.export import connect

    out: dict = {"steam_models_missing": [], "variants_without_listings": []}
    try:
        df = connect()("select gpu_model, vendor, first_seen, latest_share_pct from marts.catalog_gaps order by 4 desc")
        out["steam_models_missing"] = json.loads(df.to_json(orient="records", date_format="iso"))
    except Exception as e:  # never let the gap check break a run
        log.warning("catalog gap check failed: %s", e)
    lp = private_dir() / "raw_meta" / "keepa_listings.json"
    if lp.exists():
        listings = json.loads(lp.read_text())
        for c in read_csv_config("gpu_catalog.csv"):
            v = listings.get(f"{c['gpu_model']}|{c['variant']}")
            if v is not None and not v.get("asins"):
                out["variants_without_listings"].append(f"{c['gpu_model']} {c['variant']}")
    return out


def purge_keepa_if_due() -> dict | None:
    """Keepa T&C s.18(8): delete stored API data within 60 days of the end of the
    subscription. Runs unattended once keepa.terminated_on is set; the workflow
    then deletes the private caches too (it looks for the .purged marker)."""
    import datetime as dt
    import shutil

    from gmm.core import private_dir
    c = load_sources_config().get("keepa", {})
    if not c.get("terminated_on"):
        return None
    due = dt.date.fromisoformat(str(c["terminated_on"])) + dt.timedelta(days=int(c.get("purge_after_days", 30)))
    if utcnow().date() < due:
        return {"purge_due": str(due)}
    for p in (private_dir() / "raw" / "keepa_prices", private_dir() / "raw_meta"):
        shutil.rmtree(p, ignore_errors=True)
    private_dir().mkdir(parents=True, exist_ok=True)
    (private_dir() / ".purged").write_text(utcnow().isoformat())
    log.warning("keepa data purged (terminated_on %s)", c["terminated_on"])
    return {"purged": True}


def cmd_run(args) -> int:
    from gmm import export as exp
    from gmm import load as ld
    from gmm import transform as tr

    report: dict = {"run_at": utcnow().isoformat(), "target": ld.target(), "published": False}
    report["ingest"] = ingest(args.only, args.force, args.offline)
    report["keepa_purge"] = purge_keepa_if_due()
    from gmm.sources.earnings_releases import reparse_stored
    report["releases_reparsed"] = reparse_stored()
    try:
        report["load"] = ld.load()
        from gmm import completeness
        report["completeness"] = completeness.check(report["load"])
        if report["completeness"]:
            for p in report["completeness"]:
                log.error("completeness: %s", p["detail"])
            raise RuntimeError("raw data incomplete: " + "; ".join(p["table"] for p in report["completeness"]))
        report["dbt"] = tr.build()
    except Exception as e:
        report["dbt"] = {"ok": False, "errors": [{"node": "load/transform", "message": str(e)[:1000]}]}
    # A failed critical source blocks the export: publishing would stamp a fresh run time on data
    # that did not refresh (the space site's 2026-12-11 incident). The last good files stay.
    critical_failed = [n for n, r in report["ingest"].items() if r.get("status") == "failed" and r.get("critical")]
    if critical_failed and report["dbt"].get("ok"):
        report["blocked_by"] = {"critical_sources": critical_failed}
        log.error("publish gate BLOCKED: critical source failed: %s", ", ".join(critical_failed))
    if report["dbt"].get("ok") and not critical_failed:
        # Checks against primary sources (golden figures, reconciliation,
        # EDGAR freshness, earnings releases). A failure holds that section
        # at its last verified version instead of publishing it.
        from gmm import verify
        if args.offline:
            os.environ.setdefault("GMM_GOLDEN_FILE", str(verify.REPO_ROOT / "tests" / "fixtures" / "golden_offline.csv"))
        try:
            ver = verify.run(exp.connect(), http=None if args.offline else Http(), write=not args.no_publish)
            held = {s for s, v in ver["sections"].items() if v["status"] == "held"}
            report["verification"] = {"counts": ver["counts"], "held": sorted(held),
                                      "pending_results": ver["pending_results"],
                                      "failed": [c["detail"] for c in ver["checks"] if c["status"] == "fail"][:20],
                                      "warnings": [c["detail"] for c in ver["checks"] if c["status"] == "warn"][:20]}
        except Exception as e:  # the verifier itself broke: hold everything rather than publish unchecked
            log.error("verification crashed: %s", e)
            held = set(verify.SECTIONS)
            report["verification"] = {"error": str(e)[:500], "held": sorted(held)}
        if not args.no_publish:
            report["export"] = exp.export(held=held)
            report["published"] = True
        report["gate"] = "passed" if not held else "partial"
    else:
        report["gate"] = "blocked"
        log.error("publish gate BLOCKED: public data left at last good version")
    report["stale"] = stale_sources()
    report["catalog_gaps"] = catalog_gaps() if report["gate"] == "passed" else None
    log.info("catalog gaps: %s", json.dumps(report["catalog_gaps"], default=str))
    other_failed = [n for n, r in report["ingest"].items() if r.get("status") == "failed" and not r.get("critical")]
    if report["gate"] == "blocked" or critical_failed:
        report["status"] = "failed"
    elif other_failed or report["stale"] or report.get("verification", {}).get("held") \
            or report.get("verification", {}).get("warnings"):
        report["status"] = "degraded"
    else:
        report["status"] = "ok"
    report["failed_sources"] = critical_failed + other_failed
    exp.write_status(report)
    (data_dir() / "run_report.json").write_text(json.dumps(report, indent=2, default=str))
    log.info("run status: %s (gate %s, failed sources %s, stale %s)", report["status"], report["gate"],
             report["failed_sources"], [s["source"] for s in report["stale"]])
    return 1 if report["status"] == "failed" else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gmm")
    p.add_argument("command", choices=["run", "ingest", "load", "transform", "export"])
    p.add_argument("--only", type=lambda s: [x.strip() for x in s.split(",") if x.strip()], default=None,
                   help="comma-separated source names")
    p.add_argument("--force", action="store_true", help="ignore cadence (and enable flags when used with --only)")
    p.add_argument("--offline", action="store_true", help="serve fixture payloads instead of calling the network")
    p.add_argument("--no-publish", action="store_true", help="build and test but do not export public files")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "ingest":
        res = ingest(args.only, args.force, args.offline)
        print(json.dumps(res, indent=2, default=str))
        return 1 if any(r.get("status") == "failed" for r in res.values()) else 0
    if args.command == "load":
        from gmm.load import load
        print(load())
        return 0
    if args.command == "transform":
        from gmm.transform import build
        s = build()
        print(json.dumps({k: v for k, v in s.items() if k != "warnings"}, indent=2))
        return 0 if s["ok"] else 1
    if args.command == "export":
        from gmm.export import export
        print(export())
        return 0
    return 2
