"""BLS time series: CPI computer price indexes and PPI for semiconductors.

API v2 with BLS_API_KEY (500 queries/day, 20 years per query); without a
key we fall back to v1 (25 queries/day, 10 years per query). History is
upserted so the stored series grows beyond any single query window.
"""
from __future__ import annotations

import datetime as dt
import os

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
COLUMNS = ["series_id", "year", "period", "month", "value", "footnotes", "fetched_at"]


def parse(payload: dict, fetched_at: str) -> tuple[pd.DataFrame, list[str]]:
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError(f"BLS: {payload.get('status')} {payload.get('message')}")
    rows, missing = [], []
    for s in payload["Results"]["series"]:
        if not s.get("data"):
            missing.append(s["seriesID"])
        for d in s.get("data", []):
            if not d["period"].startswith("M") or d["period"] == "M13":
                continue  # skip annual averages
            if d["value"] in ("-", ""):
                continue
            rows.append({"series_id": s["seriesID"], "year": int(d["year"]), "period": d["period"],
                         "month": dt.date(int(d["year"]), int(d["period"][1:]), 1),
                         "value": float(d["value"]),
                         "footnotes": "; ".join(f.get("text", "") for f in d.get("footnotes", []) if f),
                         "fetched_at": fetched_at})
    return pd.DataFrame(rows, columns=COLUMNS), missing


def run(cfg: dict, http: Http) -> SourceResult:
    key = os.environ.get("BLS_API_KEY")
    url, span = (V2, 20) if key else (V1, 10)
    series = [r["series_id"] for r in read_csv_config("bls_series.csv")]
    path = raw_dir("bls_series") / "bls_series.parquet"
    this_year = dt.date.today().year
    first = int(cfg.get("start_year", 2005))
    if path.exists():  # incremental: only the last two years
        first = this_year - 1
    fetched_at = utcnow().isoformat()
    frames, missing = [], set()
    y = first
    while y <= this_year:
        body = {"seriesid": series, "startyear": str(y), "endyear": str(min(this_year, y + span - 1))}
        if key:
            body["registrationkey"] = key
        df, miss = parse(http.post(url, json=body).json(), fetched_at)
        frames.append(df)
        missing |= set(miss)
        y += span
    df = pd.concat(frames, ignore_index=True)
    if df.empty:
        raise SourceError("BLS returned no observations")
    stored = upsert_parquet(df, path, keys=["series_id", "month"])
    return SourceResult(rows=len(df), detail={"api": "v2" if key else "v1",
                                              "series_without_new_data": sorted(missing),
                                              "stored_rows": len(stored)},
                        last_data_date=str(df["month"].max()))
