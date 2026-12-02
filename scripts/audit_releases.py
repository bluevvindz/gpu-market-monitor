"""Audit the release parser on one company's whole 8-K Item 2.02 history (read-only, prints only).

For every earnings release since `since`: what the parser read (revenue, quarter end, guided range)
and, when no guidance matched, the release's own outlook sentences, so new formats can be added.

    python scripts/audit_releases.py 1045810 2010-01-01
"""
from __future__ import annotations

import json
import os
import re
import sys

import pandas as pd

from gmm.core import Http, read_csv_config
from gmm.sources.earnings_releases import fetch_release, release_filings
from gmm.sources.release_headlines import parse_headline

OUTLOOK = re.compile(r"[^.]{0,200}\b(expect|expects|outlook|guidance|forecast|anticipate)[^.]{0,250}"
                     r"(\$\s?[\d.,]+\s?(?:billion|million)|percent|%)[^.]{0,200}\.", re.I)


def fmt(v) -> str:
    return "-" if v is None else f"{v / 1e9:.3f}B"


def main(cik: str, since: str = "2010-01-01") -> None:
    dump = os.environ.get("RELEASE_DUMP_DIR")  # optional: save each release's text for offline parser work
    co = next(c for c in read_csv_config("companies.csv") if int(c["cik"]) == int(cik))
    http = Http()
    fs = sorted(release_filings(http, int(cik), since), key=lambda f: f["filed"])
    print(f"{co['ticker']}: {len(fs)} Item 2.02 8-Ks since {since}")
    n_guide = 0
    for f in fs:
        try:
            url, text = fetch_release(http, f)
        except Exception as e:
            print(f"{f['filed']} {f['accn']} FETCH ERROR {e}")
            continue
        if not url:
            print(f"{f['filed']} {f['accn']} no EX-99.1")
            continue
        if dump:
            os.makedirs(dump, exist_ok=True)
            with open(os.path.join(dump, f"{co['ticker']}_{f['filed']}_{f['accn']}.json"), "w") as fh:
                json.dump({**f, "ticker": co["ticker"], "url": url, "text": text}, fh)
        p = parse_headline(text, pd.Timestamp(f["filed"]).date(), int(co["fiscal_year_end_month"]))
        g = (p["guide_low_usd"], p["guide_high_usd"])
        n_guide += g[0] is not None
        print(f"{f['filed']} {f['accn']} rev={fmt(p['revenue_usd'])} q_end={p['period_end']} "
              f"guide={fmt(g[0])}..{fmt(g[1])} {url.rsplit('/', 1)[-1]}")
        if g[0] is None:
            for m in list(OUTLOOK.finditer(re.sub(r"\s+", " ", text)))[:3]:
                print("    > " + m.group(0).strip()[:420])
    print(f"{co['ticker']}: guidance parsed in {n_guide} of {len(fs)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
