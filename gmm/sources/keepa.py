"""Amazon GPU price history from Keepa (paid; disabled by default).

Enable with `keepa.enabled: true` in config/sources.yml, a KEEPA_API_KEY
secret, and ASINs in transform/seeds/keepa_asins.csv. One request fetches up to 100
ASINs with full price history; tokens are the constraint, not requests.

Keepa time = minutes since 2011-01-01 UTC. Prices are integer cents; -1
means no offer (out of stock).
"""
from __future__ import annotations

import datetime as dt
import os

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, upsert_parquet, utcnow

URL = "https://api.keepa.com/product?key={key}&domain={domain}&asin={asins}&history=1"
KEEPA_EPOCH = dt.datetime(2011, 1, 1, tzinfo=dt.UTC)
SERIES = {0: "amazon", 1: "new_3p", 18: "buy_box"}


def decode(csv_list: list | None) -> list[tuple[dt.datetime, float | None]]:
    if not csv_list:
        return []
    out = []
    for i in range(0, len(csv_list) - 1, 2):
        t, p = csv_list[i], csv_list[i + 1]
        out.append((KEEPA_EPOCH + dt.timedelta(minutes=int(t)), None if p < 0 else p / 100.0))
    return out


def run(cfg: dict, http: Http) -> SourceResult:
    key = os.environ.get("KEEPA_API_KEY")
    if not key:
        raise SourceError("keepa enabled but KEEPA_API_KEY is not set")
    asins = read_csv_config("keepa_asins.csv")
    if not asins:
        raise SourceError("keepa enabled but transform/seeds/keepa_asins.csv is empty")
    meta = {a["asin"]: a for a in asins}
    fetched_at = utcnow().isoformat()
    rows = []
    for i in range(0, len(asins), 100):
        batch = ",".join(a["asin"] for a in asins[i:i + 100])
        j = http.get(URL.format(key=key, domain=cfg.get("domain", 1), asins=batch), timeout=120).json()
        if "error" in j:
            raise SourceError(f"keepa error: {j['error']}")
        for p in j.get("products", []):
            m = meta.get(p["asin"], {})
            for idx, name in SERIES.items():
                csvs = p.get("csv") or []
                for ts, price in decode(csvs[idx] if idx < len(csvs) else None):
                    rows.append({"asin": p["asin"], "gpu_model": m.get("gpu_model"), "vendor": m.get("vendor"),
                                 "board_partner": m.get("board_partner"), "title": p.get("title"),
                                 "series": name, "observed_at": ts, "price_usd": price,
                                 "fetched_at": fetched_at})
    df = pd.DataFrame(rows)
    if df.empty:
        raise SourceError("keepa returned no price points")
    upsert_parquet(df, raw_dir("keepa_prices") / "keepa_prices.parquet", keys=["asin", "series", "observed_at"])
    return SourceResult(rows=len(df), last_data_date=str(df["observed_at"].max().date()))
