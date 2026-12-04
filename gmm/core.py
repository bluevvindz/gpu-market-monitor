"""Shared plumbing: paths, config, HTTP, Parquet storage, run state."""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import requests
import yaml

log = logging.getLogger("gmm")

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
# Reference lists double as dbt seeds, so they live with the dbt project.
SEEDS_DIR = REPO_ROOT / "transform" / "seeds"


def data_dir() -> Path:
    """Everything persisted between runs lives here (the `data` branch in CI)."""
    return Path(os.environ.get("GMM_DATA_DIR", REPO_ROOT / "data")).resolve()


# Licensed data we may not redistribute (Keepa) lives outside the public data
# branch. In CI this is a runner directory persisted with actions/cache.
# News candidates hold company feed descriptions and filing excerpts we read but do not republish;
# news articles are GDELT headline lists (third-party headlines: we publish only aggregates and a few links).
# Daily stock prices come from Yahoo Finance / Stooq, whose terms allow personal use, not
# redistribution: the site and the event studies use them, the data branch never carries them.
PRIVATE_TABLES = {"keepa_prices", "news_candidates", "news_articles", "prices_daily"}


def move_private_tables() -> None:
    """A table that became private keeps its history: its old copy under the public data dir
    moves to the private dir (when that has none yet) and never stays on the public side."""
    import shutil
    for table in PRIVATE_TABLES:
        legacy, new = data_dir() / "raw" / table, private_dir() / "raw" / table
        if not legacy.is_dir() or legacy.resolve() == new.resolve():
            continue
        if any(new.glob("*")):
            shutil.rmtree(legacy)
        else:
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(new, ignore_errors=True)
            shutil.move(str(legacy), str(new))


def private_dir() -> Path:
    return Path(os.environ.get("GMM_PRIVATE_DIR", data_dir().parent / "data_private")).resolve()


def table_root(table: str) -> Path:
    return (private_dir() if table in PRIVATE_TABLES else data_dir()) / "raw" / table


def raw_dir(table: str) -> Path:
    p = table_root(table)
    p.mkdir(parents=True, exist_ok=True)
    return p


def public_dir() -> Path:
    p = data_dir() / "public" / "v1"
    p.mkdir(parents=True, exist_ok=True)
    return p


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


# --------------------------------------------------------------------- config

def load_sources_config() -> dict[str, dict[str, Any]]:
    with open(CONFIG_DIR / "sources.yml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def read_csv_config(name: str) -> list[dict[str, str]]:
    with open(SEEDS_DIR / name, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ----------------------------------------------------------------------- http

class SourceError(RuntimeError):
    """A source failed in a way that should mark it failed for this run."""


def default_user_agent() -> str:
    # The SEC requires a descriptive User-Agent with a contact address.
    # It comes from the SEC_USER_AGENT secret so no address lives in the repo.
    return os.environ.get("SEC_USER_AGENT") or "gpu-market-monitor/0.1 (+https://github.com)"


class Http:
    """requests.Session with polite rate limiting and retry/backoff."""

    def __init__(self, min_interval: float = 0.15, user_agent: str | None = None):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = user_agent or default_user_agent()
        self.s.headers["Accept-Encoding"] = "gzip, deflate"
        self.min_interval = min_interval
        self._last = 0.0

    def request(self, method: str, url: str, *, retries: int = 4, timeout: float = 60,
                ok_statuses: tuple[int, ...] = (200,), **kw) -> requests.Response:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self.s.request(method, url, timeout=timeout, **kw)
                if r.status_code in ok_statuses:
                    return r
                if r.status_code in (429, 500, 502, 503, 504, 520, 522, 524):
                    last_exc = SourceError(f"HTTP {r.status_code} for {url}")
                else:
                    raise SourceError(f"HTTP {r.status_code} for {url}: {r.text[:200]!r}")
            except requests.RequestException as e:
                last_exc = e
            if attempt < retries:
                time.sleep(min(60, 2 ** attempt * 2))
        raise SourceError(f"giving up on {url}: {last_exc}")

    def get(self, url: str, **kw) -> requests.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> requests.Response:
        return self.request("POST", url, **kw)


# -------------------------------------------------------------------- storage

def write_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(path)


def upsert_parquet(df: pd.DataFrame, path: Path, keys: list[str]) -> pd.DataFrame:
    """Merge df into an existing Parquet file; new rows win on key collision."""
    if path.exists():
        old = pd.read_parquet(path)
        df = pd.concat([old, df], ignore_index=True)
    df = df.drop_duplicates(subset=keys, keep="last")
    df = df.sort_values(keys).reset_index(drop=True)
    write_parquet(df, path)
    return df


def save_html(table: str, name: str, html: str) -> Path:
    p = data_dir() / "raw_html" / table / f"{name}.html.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        f.write(html)
    return p


# ---------------------------------------------------------------------- state

@dataclass
class SourceResult:
    rows: int = 0
    detail: dict[str, Any] = field(default_factory=dict)
    last_data_date: str | None = None


class State:
    """Per-source run bookkeeping persisted in data/state.json."""

    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "state.json"
        self.data: dict[str, Any] = {"sources": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.setdefault("sources", {})

    def source(self, name: str) -> dict[str, Any]:
        return self.data["sources"].setdefault(name, {})

    def hours_since_success(self, name: str) -> float | None:
        ts = self.source(name).get("last_success_at")
        if not ts:
            return None
        return (utcnow() - dt.datetime.fromisoformat(ts)).total_seconds() / 3600

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
