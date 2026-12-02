"""One-off research probe for the memory-squeeze question. Not part of the pipeline.

Writes summary-level outputs to research/memory/out/. Keepa data is reduced to
monthly medians per GPU variant (statistics, as the site already displays);
no listing-level prices or ASINs are written.
"""
from __future__ import annotations

import html, io, json, os, re, sys, time, traceback
from pathlib import Path

import numpy as np
import pandas as pd
import requests

OUT = Path("research/memory/out"); OUT.mkdir(parents=True, exist_ok=True)
UA = os.environ.get("SEC_USER_AGENT") or "gmm-research research@example.com"
S = requests.Session(); S.headers["User-Agent"] = UA
LOG = []

def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); LOG.append(s)

def get(url, **kw):
    for i in range(4):
        try:
            r = S.get(url, timeout=60, **kw)
            if r.status_code == 200: return r
            log("HTTP", r.status_code, url)
        except Exception as e:
            log("ERR", e, url)
        time.sleep(1 + i * 2)
    return None

# ---------------- A. Keepa street prices ----------------
def keepa():
    p = Path(os.environ.get("GMM_PRIVATE_DIR", "data_private")) / "raw/keepa_prices/keepa_prices.parquet"
    if not p.exists():
        root = p.parents[2]
        log("keepa: no private cache found at", p, "contents:", [str(x) for x in root.rglob("*")][:30] if root.exists() else "no dir"); return
    df = pd.read_parquet(p)
    log("keepa rows", len(df), "asins", df.asin.nunique(), "range", df.observed_at.min(), df.observed_at.max())
    cat = pd.read_csv("transform/seeds/gpu_catalog.csv")
    df["observed_at"] = pd.to_datetime(df["observed_at"], utc=True)
    out = []
    # Step series -> daily value per listing per series (forward fill up to 30 days), then the
    # lowest of amazon/new_3p/buy_box per listing-day = what a buyer could pay that day.
    for (asin, series), g in df.groupby(["asin", "series"]):
        g = g.sort_values("observed_at").drop_duplicates("observed_at", keep="last")
        s = g.set_index("observed_at")["price_usd"]
        s.index = s.index.floor("D"); s = s[~s.index.duplicated(keep="last")]
        idx = pd.date_range(s.index.min(), min(s.index.max() + pd.Timedelta(days=1), pd.Timestamp.now(tz="UTC").floor("D")), freq="D")
        d = s.reindex(idx).ffill(limit=30)
        m = g.iloc[0]
        out.append(pd.DataFrame({"day": idx, "asin": asin, "series": series, "price": d.values,
                                 "gpu_model": m.gpu_model, "variant": m.variant, "vendor": m.vendor}))
    daily = pd.concat(out)
    lst = daily.dropna(subset=["price"]).groupby(["day", "asin", "gpu_model", "variant", "vendor"])["price"].min().reset_index()
    lst = lst.merge(cat[["gpu_model", "variant", "msrp_usd", "launch_month", "generation"]], on=["gpu_model", "variant"], how="left")
    # drop absurd listings (bundles / mismatches): outside 0.5x..6x MSRP
    lst = lst[(lst.price > 0.5 * lst.msrp_usd) & (lst.price < 6 * lst.msrp_usd)]
    lst["month"] = lst.day.dt.tz_localize(None).dt.to_period("M").dt.to_timestamp()
    # per variant-month: median across listing-days of the cheapest listing each day, and the median listing
    cheapest = lst.groupby(["day", "month", "gpu_model", "variant", "vendor", "generation", "msrp_usd"])["price"].min().reset_index()
    mv = cheapest.groupby(["month", "gpu_model", "variant", "vendor", "generation", "msrp_usd"]).agg(
        cheapest_median=("price", "median"), days=("price", "size")).reset_index()
    nlist = lst.groupby(["month", "gpu_model", "variant"])["asin"].nunique().rename("listings").reset_index()
    mv = mv.merge(nlist, on=["month", "gpu_model", "variant"])
    mv["gb"] = mv.variant.str.extract(r"(\d+)").astype(float)
    mv["premium_pct"] = (mv.cheapest_median / mv.msrp_usd - 1) * 100
    mv["over_msrp_usd"] = mv.cheapest_median - mv.msrp_usd
    mv = mv[mv.month >= "2024-01-01"]
    mv.round(1).to_csv(OUT / "keepa_variant_month.csv", index=False)  # monthly medians only (statistics)
    log("keepa variant-months", len(mv))

# ---------------- B. SEC filings text ----------------
def sec_snippets(cik: int, ticker: str, forms=("10-Q", "10-K", "8-K"), since="2024-06-01", pats=()):
    j = get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
    if not j: return
    j = j.json(); r = j["filings"]["recent"]
    rows = [dict(form=f, date=d, accn=a, doc=p) for f, d, a, p in zip(r["form"], r["filingDate"], r["accessionNumber"], r["primaryDocument"]) if f in forms and d >= since]
    res = []
    for row in rows:
        a = row["accn"].replace("-", "")
        urls = [f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/{row['doc']}"]
        if row["form"] == "8-K":
            idx = get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/index.json")
            if not idx: continue
            ex = [i["name"] for i in idx.json()["directory"]["item"] if re.search(r"ex-?99", i["name"], re.I) and i["name"].endswith((".htm", ".html"))]
            if not ex: continue
            urls = [f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/{e}" for e in ex[:2]]
        for u in urls:
            t = get(u)
            if not t: continue
            txt = re.sub(r"<[^>]+>", " ", t.text); txt = html.unescape(txt); txt = re.sub(r"\s+", " ", txt)
            sents = re.split(r"(?<=[.;])\s+(?=[A-Z])", txt)
            for s in sents:
                if any(re.search(p, s, re.I) for p in pats) and len(s) < 900:
                    res.append(dict(ticker=ticker, form=row["form"], filed=row["date"], url=u, text=s.strip()))
            time.sleep(0.25)
    seen = set(); ded = []
    for x in res:
        k = (x["filed"], x["text"][:200])
        if k not in seen: seen.add(k); ded.append(x)
    (OUT / f"sec_{ticker}.json").write_text(json.dumps(ded, indent=1))
    log(ticker, "filings", len(rows), "snippets", len(ded))

def micron_xbrl_tech():
    """Revenue by technology (DRAM/NAND) from the XBRL frames in each 10-Q/10-K instance."""
    j = get("https://data.sec.gov/submissions/CIK0000723125.json")
    if not j: return
    r = j.json()["filings"]["recent"]
    rows = [(f, d, a) for f, d, a in zip(r["form"], r["filingDate"], r["accessionNumber"]) if f in ("10-Q", "10-K") and d >= "2022-01-01"]
    out = []
    for f, d, a in rows:
        a2 = a.replace("-", "")
        idx = get(f"https://www.sec.gov/Archives/edgar/data/723125/{a2}/index.json")
        if not idx: continue
        xs = [i["name"] for i in idx.json()["directory"]["item"] if i["name"].endswith("_htm.xml")]
        if not xs: continue
        x = get(f"https://www.sec.gov/Archives/edgar/data/723125/{a2}/{xs[0]}")
        if not x: continue
        t = x.text
        ctx = {}
        for m in re.finditer(r'<(?:xbrli:)?context id="([^"]+)"[^>]*>(.*?)</(?:xbrli:)?context>', t, re.S):
            body = m.group(2)
            mem = re.findall(r'<(?:xbrldi:)?explicitMember dimension="([^"]+)"[^>]*>([^<]+)<', body)
            st = re.search(r"<(?:xbrli:)?startDate>([^<]+)", body); en = re.search(r"<(?:xbrli:)?endDate>([^<]+)", body)
            ctx[m.group(1)] = (mem, st.group(1) if st else None, en.group(1) if en else None)
        if not out: log("micron xbrl", xs[0], "contexts", len(ctx), "members", sorted({mm[1] for c in ctx.values() for mm in c[0]})[:40])
        for m in re.finditer(r'<us-gaap:(RevenueFromContractWithCustomerExcludingAssessedTax|Revenues)\b[^>]*contextRef="([^"]+)"[^>]*>([^<]+)<', t):
            mem, st, en = ctx.get(m.group(2), ([], None, None))
            if len(mem) == 1 and re.search(r"DRAM|NAND|Other", mem[0][1], re.I):
                out.append(dict(form=f, filed=d, accn=a, axis=mem[0][0], member=mem[0][1], start=st, end=en, usd=float(m.group(3))))
        time.sleep(0.3)
    if not out: log("micron: no technology members found"); return
    pd.DataFrame(out).drop_duplicates(["member", "start", "end"]).sort_values(["end", "member"]).to_csv(OUT / "micron_revenue_by_technology.csv", index=False)
    log("micron tech rows", len(out))

# ---------------- C. BLS PPI series discovery ----------------
def bls():
    found = []
    for survey in ("pc", "wp"):
        r = get(f"https://download.bls.gov/pub/time.series/{survey}/{survey}.series")
        if not r: continue
        for line in r.text.splitlines():
            if re.search(r"memor|DRAM|semiconductor|integrated microcircuit|graphics|video card|computer storage", line, re.I):
                found.append(f"{survey}\t{line}")
    (OUT / "bls_candidate_series.txt").write_text("\n".join(found))
    log("bls candidates", len(found))
    ids = []
    for f in found:
        parts = f.split("\t")
        sid = parts[1].strip()
        if re.search(r"memor|DRAM|integrated microcircuit", f, re.I): ids.append(sid)
    ids = ids[:45] + ["PCU334413334413"]
    key = os.environ.get("BLS_API_KEY")
    data = []
    for i in range(0, len(ids), 25):
        body = {"seriesid": ids[i:i+25], "startyear": "2019", "endyear": "2026"}
        if key: body["registrationkey"] = key
        try:
            j = S.post("https://api.bls.gov/publicAPI/v2/timeseries/data/", json=body, timeout=60).json()
            for s in j.get("Results", {}).get("series", []):
                for d in s["data"]:
                    if d["period"].startswith("M") and d["period"] != "M13":
                        data.append(dict(series_id=s["seriesID"], month=f"{d['year']}-{d['period'][1:]}", value=d["value"]))
            log("bls msg", j.get("message"))
        except Exception as e:
            log("bls err", e)
    pd.DataFrame(data).to_csv(OUT / "bls_memory_series.csv", index=False)

def census():
    key = os.environ.get("CENSUS_API_KEY")
    rows = []
    for hs in ("854232", "847330", "854231"):
        for lvl in ("HS6",):
            r = get("https://api.census.gov/data/timeseries/intltrade/imports/hs",
                    params={"get": "GEN_VAL_MO,GEN_QY1_MO,UNIT_QY1,CON_VAL_MO", "I_COMMODITY": hs, "COMM_LVL": lvl,
                            "time": "from 2019-01", **({"key": key} if key else {})})
            if not r: continue
            j = r.json(); hdr = j[0]
            rows += [dict(zip(hdr, v)) | {"hs": hs} for v in j[1:]]
    pd.DataFrame(rows).to_csv(OUT / "census_imports.csv", index=False)
    log("census rows", len(rows))

def main():
    for name, fn in [("census", census), ("keepa", keepa), ("micron_xbrl", micron_xbrl_tech),
                     # ("sec_MU", lambda: sec_snippets(723125, "MU", pats=(r"DRAM.*(price|ASP|bit shipment|supply|HBM)", r"HBM.*(capacity|supply|wafer|trade ratio)", r"(average selling price|ASP).*DRAM"))),
                     # ("sec_NVDA", lambda: sec_snippets(1045810, "NVDA", pats=(r"(memory|DRAM|GDDR).*(supply|constrain|cost|shortage|price)", r"Gaming.*(supply|constrain|memory)"))),
                     # ("sec_AMD", lambda: sec_snippets(2488, "AMD", pats=(r"(memory|DRAM|GDDR).*(supply|constrain|cost|shortage|price)", r"[Gg]aming.*(supply|memory|graphics)"))),
                     ]:
        try:
            fn()
        except Exception:
            log(name, "FAILED", traceback.format_exc())
    (OUT / "log.txt").write_text("\n".join(LOG))

if __name__ == "__main__":
    main()
