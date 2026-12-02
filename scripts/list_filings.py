"""Print a company's most recent SEC filings (form, filed, report date, items, primary doc).

    python scripts/list_filings.py 1045810 [count]
"""
from __future__ import annotations

import sys

from gmm.core import Http


def main(cik: str, n: str = "15") -> None:
    r = Http().get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json").json()["filings"]["recent"]
    for i in range(min(int(n), len(r["form"]))):
        print(r["form"][i], r["filingDate"][i], r["reportDate"][i], r["accessionNumber"][i],
              r.get("items", [""] * 999)[i], r["primaryDocument"][i])


if __name__ == "__main__":
    main(*sys.argv[1:3])
