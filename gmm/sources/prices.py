"""Daily stock / ETF prices.

Primary: Yahoo Finance chart endpoint (unofficial, no key, gives adjusted
close). Fallback: Stooq CSV (no key, unadjusted). Each row records which
provider served it, so a silent provider switch is visible downstream.

Adjustment basis (audit 23): only Yahoo's own adjusted close is stored as adj_close. A Stooq
close, or a Yahoo response without an adjusted series, has unknown dividend adjustment, so its
adj_close stays empty rather than copying the raw close, and a fallback never overwrites a day
Yahoo already supplied. Downstream, a window with a missing adjusted close is held, not stitched.
Permission to use either provider is not settled: see docs/DATA_RIGHTS.md.
"""
from __future__ import annotations

import io
import time

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

YAHOO = ("https://query1.finance.yahoo.com/v8/finance/chart/{t}"
         "?period1={p1}&period2={p2}&interval=1d&events=div%2Csplit&includeAdjustedClose=true")
STOOQ = "https://stooq.com/q/d/l/?s={t}.us&i=d"
COLUMNS = ["ticker", "date", "open", "high", "low", "close", "adj_close", "volume", "provider", "fetched_at"]


def parse_yahoo(payload: dict, ticker: str) -> pd.DataFrame:
    res = (payload.get("chart") or {}).get("result") or []
    if not res:
        raise SourceError(f"yahoo: empty result for {ticker}: {payload.get('chart', {}).get('error')}")
    r = res[0]
    ts = r.get("timestamp") or []
    q = r["indicators"]["quote"][0]
    adj = (r["indicators"].get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
    tz = r.get("meta", {}).get("exchangeTimezoneName", "America/New_York")
    dates = pd.to_datetime(ts, unit="s", utc=True).tz_convert(tz).date
    df = pd.DataFrame({"ticker": ticker, "date": dates, "open": q["open"], "high": q["high"],
                       "low": q["low"], "close": q["close"], "adj_close": adj, "volume": q["volume"]})
    return df.dropna(subset=["close"])


def parse_stooq(text: str, ticker: str) -> pd.DataFrame:
    if not text.lstrip().lower().startswith("date"):
        raise SourceError(f"stooq: unexpected response for {ticker}: {text[:80]!r}")
    d = pd.read_csv(io.StringIO(text))
    d.columns = [c.lower() for c in d.columns]
    return pd.DataFrame({"ticker": ticker, "date": pd.to_datetime(d["date"]).dt.date,
                         "open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"],
                         "adj_close": float("nan"), "volume": d.get("volume")})


def run(cfg: dict, http: Http) -> SourceResult:
    start = pd.Timestamp(cfg.get("start", "2010-01-01"), tz="UTC")
    p1, p2 = int(start.timestamp()), int(time.time()) + 86400
    fetched_at = utcnow().isoformat()
    out = raw_dir("prices_daily")
    providers, total, latest, errors = {}, 0, None, []
    for row in read_csv_config("price_tickers.csv"):
        t = row["ticker"]
        df, provider = None, None
        try:
            r = http.get(YAHOO.format(t=t, p1=p1, p2=p2), retries=2,
                         headers={"User-Agent": "Mozilla/5.0 (compatible; gpu-market-monitor)"})
            df, provider = parse_yahoo(r.json(), t), "yahoo"
        except Exception as e:  # fall back rather than fail the source
            errors.append(f"yahoo {t}: {e}")
            try:
                r = http.get(STOOQ.format(t=t.lower()), retries=2)
                df, provider = parse_stooq(r.text, t), "stooq"
            except Exception as e2:
                errors.append(f"stooq {t}: {e2}")
        if df is None or df.empty:
            continue
        df["provider"], df["fetched_at"] = provider, fetched_at
        df = df[COLUMNS]
        path = out / f"{t}.parquet"
        if provider != "yahoo" and path.exists():
            # A fallback only fills days the primary never supplied; it never replaces them.
            have = set(pd.read_parquet(path, columns=["date"])["date"].astype(str))
            df = df[~df["date"].astype(str).isin(have)]
        upsert_parquet(df, path, keys=["ticker", "date"])
        providers[t], total = provider, total + len(df)
        latest = max(latest or str(df["date"].max()), str(df["date"].max()))
    n = len(read_csv_config("price_tickers.csv"))
    if len(providers) < n:
        raise SourceError(f"prices: only {len(providers)}/{n} tickers loaded; {errors[:4]}")
    return SourceResult(rows=total, detail={"providers": providers, "errors": errors[:6]},
                        last_data_date=latest)
