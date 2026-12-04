"""Completeness guard: a run whose raw data shrank does not publish.

Checked right after the raw tables load, before dbt. A raw table fails when its source is
enabled and it loaded 0 rows although the source has delivered data
before (a source that never ran yet is not a loss), or fewer than (1 - MAX_DROP) of the rows it had in the last run
that published. A failure blocks the publish gate: no export, no analytics, no claims, the data
branch's public tree and the site stay at the last good version, and the alert fires.

Raw tables are cumulative (each source upserts into history), so a real shrink is a loss, not
news. When a shrink is intended (a purge, a dedup), name the table in GMM_ACCEPT_DROPS for one run.
"""
from __future__ import annotations

import json
import os

from gmm.core import State, data_dir, load_sources_config

MAX_DROP = 0.25

# raw table -> the source in config/sources.yml that fills it (default: the same name)
TABLE_SOURCE = {
    "edgar_facts": "edgar_companyfacts",
    "prices_daily": "prices",
    "bls_series": "bls",
    "micron_dram_asp": "micron_dram",
    "keepa_prices": "keepa",
}
SKIP = {"pipeline_state"}  # written by the run itself


def last_good_counts() -> dict[str, int]:
    """Raw row counts from the latest run that published (run_log.jsonl on the data branch)."""
    path = data_dir() / "run_log.jsonl"
    if not path.exists():
        return {}
    for line in reversed(path.read_text().splitlines()):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("published") and r.get("status") != "failed" and isinstance(r.get("load"), dict):
            return {k: int(v) for k, v in r["load"].items() if isinstance(v, (int, float))}
    return {}


def ever_succeeded(source: str) -> bool:
    """The source has delivered data before (a dated observation, or rows on its last run)."""
    s = State().source(source)
    return bool(s.get("last_success_at") and (s.get("last_data_date") or s.get("rows")))


def check(counts: dict[str, int], previous: dict[str, int] | None = None) -> list[dict]:
    """Problems with this run's raw row counts; empty when complete."""
    cfg = load_sources_config()
    previous = last_good_counts() if previous is None else previous
    accepted = {t.strip() for t in os.environ.get("GMM_ACCEPT_DROPS", "").split(",") if t.strip()}
    problems = []
    for table, n in sorted(counts.items()):
        source = TABLE_SOURCE.get(table, table)
        c = cfg.get(source)
        if table in SKIP or table in accepted or not c or not c.get("enabled") or c.get("terminated_on"):
            continue
        before = previous.get(table)
        if n == 0 and (before or ever_succeeded(source)):
            problems.append({"table": table, "source": source, "rows": n, "previous": before,
                             "detail": f"raw table `{table}` (source {source}) loaded 0 rows"
                                       + (f"; the last published run had {before:,}" if before else "")})
        elif before and n < before * (1 - MAX_DROP):
            problems.append({"table": table, "source": source, "rows": n, "previous": before,
                             "detail": f"raw table `{table}` (source {source}) loaded {n:,} rows, down "
                                       f"{1 - n / before:.0%} from {before:,} in the last published run"})
    return problems
