"""Every filed vintage of a company's revenue facts for one calendar year (read-only, prints only).

Shows which filing supplied each quarterly value, to tell a restatement from a tagging error.

    python scripts/facts_vintages.py 1018724 2011
"""
from __future__ import annotations

import sys

from gmm.core import Http
from gmm.sources.edgar_companyfacts import URL

CONCEPTS = ("Revenues", "SalesRevenueNet", "SalesRevenueGoodsNet", "SalesRevenueServicesNet",
            "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax")


def main(cik: str, year: str) -> None:
    facts = Http().get(URL.format(cik=int(cik))).json()["facts"].get("us-gaap", {})
    for concept in CONCEPTS:
        for f in facts.get(concept, {}).get("units", {}).get("USD", []):
            if f.get("end", "")[:4] == year or f.get("start", "")[:4] == year:
                print(f"{concept} {f.get('start')}..{f['end']} {f['val'] / 1e9:.3f}B {f['form']} fy={f.get('fy')} "
                      f"fp={f.get('fp')} filed={f['filed']} accn={f['accn']} frame={f.get('frame', '')}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
