"""List the facts int_edgar_facts_latest drops as mis-tagged comparatives, for every company (prints only).

Same rule as the dbt model: a fact is mis-tagged when other filings report exactly its value for the
period a year away, and no other filing reports that value for its own period.

    python scripts/mistagged_facts.py
"""
from __future__ import annotations

import pandas as pd

from gmm.core import Http, read_csv_config, utcnow
from gmm.sources.edgar_companyfacts import URL, flatten


def main() -> None:
    http = Http()
    for c in read_csv_config("companies.csv"):
        df = flatten(http.get(URL.format(cik=int(c["cik"]))).json(), c["ticker"], utcnow().isoformat())
        df = df[(df["unit"] == "USD") & (df["value"] != 0)].copy()
        df["start_date"] = pd.to_datetime(df["start_date"])
        df["end_date"] = pd.to_datetime(df["end_date"])
        n = 0
        for (concept, value), g in df.groupby(["concept", "value"]):
            if len(g) < 2:
                continue
            for _, a in g.iterrows():
                others = g[g["accn"] != a["accn"]]
                same = others[(others["end_date"] == a["end_date"]) & (others["start_date"].fillna(pd.Timestamp(0))
                                                                     == (a["start_date"] if pd.notna(a["start_date"]) else pd.Timestamp(0)))]
                if len(same):
                    continue
                de = (others["end_date"] - a["end_date"]).dt.days.abs()
                ds = (others["start_date"] - a["start_date"]).dt.days.abs()
                shifted = others[de.between(360, 371) & ((ds.between(360, 371)) | (others["start_date"].isna() & pd.isna(a["start_date"])))]
                if len(shifted):
                    n += 1
                    print(f"{c['ticker']} {concept} {a['start_date'].date() if pd.notna(a['start_date']) else ''}.."
                          f"{a['end_date'].date()} {value:,.0f} {a['form']} filed={a['filed']} accn={a['accn']}")
        print(f"{c['ticker']}: {n} dropped")


if __name__ == "__main__":
    main()
