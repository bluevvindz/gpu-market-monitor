"""SEC EDGAR companyfacts: every XBRL fact each company has ever reported.

https://www.sec.gov/edgar/sec-api-documentation  (free, no key, 10 req/s,
descriptive User-Agent with contact address required).

We keep a curated set of us-gaap concepts. companyfacts is the full history,
so each run rewrites one Parquet file per company; all filings (including
restatements and prior-period comparatives) are kept with their accession
number and filed date, so downstream models can choose "latest" or
"as first reported" values.
"""
from __future__ import annotations

import pandas as pd

from gmm.core import Http, SourceError, SourceResult, raw_dir, read_csv_config, utcnow

URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# concept -> (metric, priority). Lower priority wins when several concepts
# describe the same metric for the same period (companies switch tags).
CONCEPTS: dict[str, tuple[str, int]] = {
    "Revenues": ("revenue", 1),
    "RevenueFromContractWithCustomerExcludingAssessedTax": ("revenue", 2),
    "SalesRevenueNet": ("revenue", 3),
    "RevenueFromContractWithCustomerIncludingAssessedTax": ("revenue", 4),
    "CostOfRevenue": ("cost_of_revenue", 1),
    "CostOfGoodsAndServicesSold": ("cost_of_revenue", 2),
    "GrossProfit": ("gross_profit", 1),
    "ResearchAndDevelopmentExpense": ("rnd_expense", 1),
    "OperatingIncomeLoss": ("operating_income", 1),
    "NetIncomeLoss": ("net_income", 1),
    "PaymentsToAcquirePropertyPlantAndEquipment": ("capex", 1),
    "PaymentsToAcquireProductiveAssets": ("capex", 2),
    "InventoryNet": ("inventory", 1),
    "CashAndCashEquivalentsAtCarryingValue": ("cash", 1),
}

# Concepts that mean company revenue for one filer only, and only before it changed tags. AMD tagged
# total revenue as SalesRevenueGoodsNet in its 2009-2011 filings (it sells no services), so without this
# its 2010-2011 quarters had no revenue. MSFT and AMZN use the same tag for product revenue alone, so it
# is never read for them. Limited to periods before AMD's other tags start, so a reported goods figure can
# never outrank a total derived from SalesRevenueNet.
FILER_CONCEPTS: dict[str, dict[str, tuple[str, int, str]]] = {
    "AMD": {"SalesRevenueGoodsNet": ("revenue", 5, "2012-01-01")},
}

COLUMNS = ["ticker", "cik", "taxonomy", "concept", "metric", "priority", "unit",
           "start_date", "end_date", "value", "fy", "fp", "form", "filed", "accn",
           "frame", "fetched_at"]


def flatten(payload: dict, ticker: str, fetched_at: str) -> pd.DataFrame:
    rows = []
    facts = payload.get("facts", {}).get("us-gaap", {})
    extra = FILER_CONCEPTS.get(ticker, {})
    wanted = {**{c: (m, p, None) for c, (m, p) in CONCEPTS.items()}, **extra}
    for concept, (metric, prio, before) in wanted.items():
        node = facts.get(concept)
        if not node:
            continue
        for unit, items in node.get("units", {}).items():
            for it in items:
                if it.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A", "10-KT"):
                    continue
                if before and str(it.get("end", "")) >= before:
                    continue
                rows.append({
                    "ticker": ticker, "cik": int(payload.get("cik", 0)),
                    "taxonomy": "us-gaap", "concept": concept, "metric": metric,
                    "priority": prio, "unit": unit,
                    "start_date": it.get("start"), "end_date": it.get("end"),
                    "value": float(it["val"]), "fy": it.get("fy"), "fp": it.get("fp"),
                    "form": it.get("form"), "filed": it.get("filed"), "accn": it.get("accn"),
                    "frame": it.get("frame"), "fetched_at": fetched_at,
                })
    df = pd.DataFrame(rows, columns=COLUMNS)
    for c in ("start_date", "end_date", "filed"):
        df[c] = pd.to_datetime(df[c]).dt.date
    df["fy"] = pd.to_numeric(df["fy"], errors="coerce").astype("Int64")
    return df


def run(cfg: dict, http: Http) -> SourceResult:
    out = raw_dir("edgar_facts")
    fetched_at = utcnow().isoformat()
    total, latest, per = 0, None, {}
    for c in read_csv_config("companies.csv"):
        r = http.get(URL.format(cik=int(c["cik"])))
        df = flatten(r.json(), c["ticker"], fetched_at)
        if df.empty:
            raise SourceError(f"no facts parsed for {c['ticker']}")
        df.to_parquet(out / f"{c['ticker']}.parquet", index=False, compression="zstd")
        total += len(df)
        per[c["ticker"]] = len(df)
        mx = str(df["end_date"].max())
        latest = max(latest or mx, mx)
    return SourceResult(rows=total, detail={"rows_by_ticker": per}, last_data_date=latest)
