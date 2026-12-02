"""U.S. monthly imports by HS code (Census international trade API).

Tracks the customs codes that carry graphics cards and AI servers, by value,
quantity and country of origin, to show where the hardware physically goes.
Customs classification is messy, so these series stay unpublished
(census_trade.publish: false) until checked against known events.

API: https://api.census.gov/data/timeseries/intltrade/imports/hs
A key is optional at our volume (one request per code per run); set
CENSUS_API_KEY to raise the limit. Data lags about 5 weeks.
"""
from __future__ import annotations

import os
import re

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

URL = "https://api.census.gov/data/timeseries/intltrade/imports/hs"
FIELDS = ["GEN_VAL_MO", "CON_VAL_MO", "GEN_QY1_MO", "UNIT_QY1", "CTY_CODE", "CTY_NAME"]


def parse(rows: list[list[str]], hs_code: str, fetched_at: str) -> pd.DataFrame:
    if not rows or len(rows) < 2:
        return pd.DataFrame()
    df = pd.DataFrame(rows[1:], columns=rows[0])
    df = df.loc[:, ~df.columns.duplicated()]
    out = pd.DataFrame({
        "hs_code": hs_code,
        "month": pd.to_datetime(df["time"] + "-01").dt.date,
        "cty_code": df["CTY_CODE"], "cty_name": df["CTY_NAME"],
        "general_value_usd": pd.to_numeric(df["GEN_VAL_MO"], errors="coerce"),
        "consumption_value_usd": pd.to_numeric(df["CON_VAL_MO"], errors="coerce"),
        "quantity": pd.to_numeric(df["GEN_QY1_MO"], errors="coerce"),
        "quantity_unit": df["UNIT_QY1"],
        "fetched_at": fetched_at,
    })
    return out


def run(cfg: dict, http: Http) -> SourceResult:
    codes = read_csv_config("census_hs_codes.csv")
    since = str(cfg.get("since", "2019-01"))
    fetched_at = utcnow().isoformat()
    frames, errors = [], []
    for c in codes:
        lvl = f"HS{len(c['hs_code'])}"
        params = {"get": ",".join(FIELDS), "I_COMMODITY": c["hs_code"], "COMM_LVL": lvl, "time": f"from {since}"}
        key = (os.environ.get("CENSUS_API_KEY") or "").strip()  # pasted secrets often carry a newline
        if key:
            params["key"] = key
        try:
            r = http.get(URL, params=params, timeout=120, ok_statuses=(200, 204))
            if r.status_code == 204 or not r.content.strip():
                continue
            try:
                body = r.json()
            except ValueError:
                raw = os.environ.get("CENSUS_API_KEY") or ""
                shape = (f"key: {len(key)} chars, hex={all(ch in '0123456789abcdefABCDEF' for ch in key)}, "
                         f"stripped {len(raw) - len(key)} whitespace chars")  # shape only, never the key
                title = re.search(r"<title>(.*?)</title>", r.text, re.S)
                raise SourceError(f"non-JSON reply ({r.headers.get('content-type')}, "
                                  f"{title.group(1).strip() if title else r.text[:120]!r}; {shape})") from None
            frames.append(parse(body, c["hs_code"], fetched_at))
        except Exception as e:
            errors.append(f"{c['hs_code']}: {e}")
    df = pd.concat([f for f in frames if not f.empty], ignore_index=True) if frames else pd.DataFrame()
    if df.empty:
        raise SourceError(f"census_trade returned no rows: {errors[:3]}")
    upsert_parquet(df, raw_dir("census_trade") / "census_trade.parquet", keys=["hs_code", "month", "cty_code"])
    # Compact validation view in the run log: world-total imports by year and code ($bn).
    tot = df[df["cty_name"].str.upper().str.startswith("TOTAL")]
    by_year = (tot.assign(year=pd.to_datetime(tot["month"]).dt.year)
               .groupby(["hs_code", "year"])["general_value_usd"].sum().div(1e9).round(2))
    top = (df[~df["cty_name"].str.upper().str.startswith("TOTAL") & (df["cty_code"].str.len() == 4)
              & ~df["cty_code"].str.startswith("0") & ~df["cty_code"].str.contains("X")]
           .assign(year=pd.to_datetime(df["month"]).dt.year).query("year >= 2023")
           .groupby(["hs_code", "year", "cty_name"])["general_value_usd"].sum().div(1e9).round(2)
           .groupby(level=[0, 1], group_keys=False).nlargest(3))
    return SourceResult(rows=len(df), last_data_date=str(df["month"].max()),
                        detail={"errors": errors, "world_bn_by_year": {f"{k[0]}:{k[1]}": v for k, v in by_year.items()},
                                "top_origins_bn": {f"{k[0]}:{k[1]}:{k[2]}": v for k, v in top.items()}})
