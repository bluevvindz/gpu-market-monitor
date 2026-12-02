"""Keepa T&C s.18(7): raw Keepa data must never be supplied to others.

The public tree may carry Keepa-derived summaries (per GPU model) for display,
never listing-level data. This scans every public file (CSV header, JSON keys,
Parquet columns) for listing-level Keepa fields, deletes any file that has one,
and reports it so the run fails and alerts.

    python -m gmm.licensing data/public     (exit 1 if anything was removed)
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

# Columns that only exist at listing (ASIN) level in Keepa data.
RAW_KEEPA_COLUMNS = {"asin", "amazon_price_usd", "new_3p_price_usd", "buy_box_price_usd", "board_partner",
                     "keepa_series", "listing_title"}
# Datasets that used to carry raw Keepa rows; removed wherever they linger.
RETIRED = ["v1/gpu_prices_daily.csv", "v1/gpu_prices_daily.json", "v1/gpu_prices_daily.parquet"]


def _json_keys(o, depth: int = 0) -> set[str]:
    if depth > 6:
        return set()
    if isinstance(o, dict):
        keys = {str(k).lower() for k in o}
        for v in o.values():
            keys |= _json_keys(v, depth + 1)
        return keys
    if isinstance(o, list):
        keys: set[str] = set()
        for v in o[:50]:
            keys |= _json_keys(v, depth + 1)
        return keys
    return set()


def columns(path: Path) -> set[str]:
    if path.suffix == ".csv":
        with path.open(newline="") as f:
            return {c.strip().lower() for c in next(csv.reader(f), [])}
    if path.suffix == ".json":
        return _json_keys(json.loads(path.read_text() or "null"))
    if path.suffix == ".parquet":
        return {c.lower() for c in pq.read_schema(path).names}
    return set()


def scrub_public(root: Path) -> list[str]:
    """Delete retired and raw-Keepa files under `root` (the public dir). Returns violations."""
    root = Path(root)
    for rel in RETIRED:
        (root / rel).unlink(missing_ok=True)
    bad = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        try:
            hit = columns(path) & RAW_KEEPA_COLUMNS
        except Exception as e:  # unreadable public file: report, don't publish it
            hit = {f"unreadable: {e.__class__.__name__}"}
        if hit:
            path.unlink()
            bad.append(f"{path.relative_to(root)}: {sorted(hit)}")
    return bad


if __name__ == "__main__":
    found = scrub_public(Path(sys.argv[1]))
    for b in found:
        print(f"REMOVED raw Keepa data from public tree: {b}")
    sys.exit(1 if found else 0)
