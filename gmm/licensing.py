"""Keepa T&C s.18(7): raw Keepa data must never be supplied to others.

The public tree never carries listing-level data. Per-model Keepa price series
(DISPLAY_ONLY) are display material for the site's charts, not a dataset, so they
are held out of the public tree too: hold_display_only() moves them to the
private dir (private/site_display, same relative paths), the pipeline caches that
folder, and site.yml restores it into its local build copy, which is never pushed.

This scans every public file (CSV header, JSON keys, Parquet columns) for
listing-level Keepa fields, deletes any file that has one, and reports it so the
run fails and alerts.

    python -m gmm.licensing data/public     (hold display files, then scrub; exit 1 if anything was removed)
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
# Per-model Keepa price series: shown on the site, never downloadable from the data branch.
# memory_squeeze.json and analytics/facts.json carry per-model rows too (card premiums, AI-channel
# prices, an_price_<model> facts). Vendor-level series (squeeze.json) stay public.
DISPLAY_ONLY = ["v1/display/gpu_street_prices.json", "v1/analytics/prices_current.json",
                "v1/analytics/prices_weekly.json", "v1/analytics/price_premium_monthly.json",
                "v1/analytics/memory_squeeze.json", "v1/analytics/facts.json"]
SITE_DISPLAY = "site_display"


def hold_display_only(root: Path, private_root: Path) -> list[str]:
    """Move DISPLAY_ONLY files from the public tree to private_root/site_display/<same path>.
    A file that is not regenerated this run keeps its last held copy. Returns the paths moved."""
    root, dest_root = Path(root), Path(private_root) / SITE_DISPLAY
    moved = []
    for rel in DISPLAY_ONLY:
        src = root / rel
        if src.is_file():
            dest = dest_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dest)
            moved.append(rel)
    return moved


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
    bad = [f"{rel}: display-only file in the public tree" for rel in DISPLAY_ONLY if (root / rel).is_file()]
    for rel in DISPLAY_ONLY:
        (root / rel).unlink(missing_ok=True)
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
    from gmm.core import private_dir
    for rel in hold_display_only(Path(sys.argv[1]), private_dir()):
        print(f"held display-only file out of the public tree: {rel}")
    found = scrub_public(Path(sys.argv[1]))
    for b in found:
        print(f"REMOVED raw Keepa data from public tree: {b}")
    sys.exit(1 if found else 0)
