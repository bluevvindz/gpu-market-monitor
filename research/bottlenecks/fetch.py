"""Research-only fetcher (bottleneck study). Writes derived files to research/bottlenecks/data/.
Sources: TWSE MOPS monthly revenue (public mandatory disclosure), SEC EDGAR filings (public),
Coin Metrics community API (aggregated to monthly; raw daily rows are not stored)."""
import io, json, os, re, sys, time, html
import pandas as pd, requests

OUT = os.path.join(os.path.dirname(__file__), "data"); os.makedirs(OUT, exist_ok=True)
UA = os.environ.get("SEC_USER_AGENT") or "gmm-research research@example.org"
S = requests.Session(); S.headers["User-Agent"] = UA
what = sys.argv[1:] or ["tw", "sec", "crypto"]

TW = {"2330":"TSMC","2317":"Hon Hai","2382":"Quanta","3231":"Wistron","6669":"Wiwynn","2356":"Inventec",
      "2357":"ASUS","2376":"Gigabyte","2377":"MSI","3037":"Unimicron","8046":"Nan Ya PCB","3189":"Kinsus",
      "3711":"ASE","2449":"King Yuan","3661":"Alchip","3443":"GUC","2308":"Delta","2059":"King Slide",
      "2383":"Elite Material","2368":"Gold Circuit","3017":"AVC","3324":"Auras","5274":"ASPEED","3533":"Lotes",
      "3665":"BizLink","2345":"Accton","6274":"Taiwan Union Tech","2454":"MediaTek","2303":"UMC","2408":"Nanya Tech",
      "3260":"ADATA","2344":"Winbond","8299":"Phison","6515":"WinWay","6223":"MPI","3008":"Largan"}

def tw():
    rows, log = [], []
    for y in range(2010, 2027):
        for m in range(1, 13):
            if (y, m) > (2026, 11): break
            for mkt in ("sii", "otc"):
                got = False
                for suf in ("_0.html", ".html"):
                    url = f"https://mopsov.twse.com.tw/nas/t21/{mkt}/t21sc03_{y-1911}_{m}{suf}"
                    try:
                        r = S.get(url, timeout=30)
                    except Exception as e:
                        log.append(f"{url} ERR {e}"); continue
                    if r.status_code != 200 or len(r.content) < 2000: log.append(f"{url} {r.status_code} {len(r.content)}"); continue
                    txt = None
                    for enc in ("utf-8", "big5", "cp950"):
                        try: txt = r.content.decode(enc); break
                        except UnicodeDecodeError: pass
                    if txt is None: txt = r.content.decode("cp950", "ignore")
                    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S | re.I):
                        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip().replace(",", "")
                                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
                        if len(cells) >= 3 and cells[0] in TW:
                            try: rev = float(cells[2])
                            except ValueError: continue
                            rows.append({"code": cells[0], "company": TW[cells[0]], "month": f"{y}-{m:02d}-01",
                                         "revenue_ntd_k": rev, "market": mkt})
                    got = True; log.append(f"{url} ok"); break
                time.sleep(0.6)
    df = pd.DataFrame(rows).drop_duplicates(["code", "month"])
    df.to_csv(f"{OUT}/tw_monthly_revenue.csv", index=False)
    open(f"{OUT}/tw_fetch_log.txt", "w").write("\n".join(log))
    print("tw rows", len(df), df.groupby("company").month.agg(["min", "max", "count"]).to_string())

def sec():
    out = []
    for cik, tic in (("1045810", "NVDA"), ("2488", "AMD")):
        sub = S.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", timeout=30).json()
        rec = sub["filings"]["recent"]
        for form, acc, doc, date in zip(rec["form"], rec["accessionNumber"], rec["primaryDocument"], rec["filingDate"]):
            if form not in ("10-K", "10-Q") or date < "2014-01-01": continue
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{doc}"
            time.sleep(0.25)
            try: t = S.get(url, timeout=60).text
            except Exception as e: print("ERR", url, e); continue
            t = html.unescape(re.sub(r"<[^>]+>", " ", t)); t = re.sub(r"\s+", " ", t)
            for s in re.split(r"(?<=[.;])\s+(?=[A-Z])", t):
                if len(s) < 700 and re.search(r"\d+\s?%", s) and re.search(r"(customer|Customer|indirect|direct)", s) \
                   and re.search(r"(revenue|Revenue)", s) and re.search(r"(accounted|represented|attributable)", s):
                    out.append({"ticker": tic, "form": form, "filed": date, "url": url, "sentence": s.strip()})
    pd.DataFrame(out).drop_duplicates(["ticker", "filed", "sentence"]).to_csv(f"{OUT}/customer_concentration_sentences.csv", index=False)
    print("sec sentences", len(out))

def crypto():
    res = {}
    for asset in ("eth", "btc"):
        for metric in ("PriceUSD", "HashRate", "IssTotUSD", "FeeTotUSD", "RevUSD"):
            url = ("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=%s&metrics=%s"
                   "&frequency=1d&start_time=2015-08-01&page_size=10000" % (asset, metric))
            data = []
            while url:
                r = S.get(url, timeout=60)
                if r.status_code != 200: print(asset, metric, r.status_code, r.text[:200]); data = []; break
                j = r.json(); data += j.get("data", []); url = j.get("next_page_url"); time.sleep(0.3)
            if data:
                s = pd.Series({pd.Timestamp(d["time"][:10]): float(d[metric]) for d in data if d.get(metric) not in (None, "")})
                res[f"{asset}_{metric}"] = s
    df = pd.DataFrame(res).sort_index()
    m = df.resample("MS").mean()  # monthly averages only
    m.index.name = "month"; m.to_csv(f"{OUT}/crypto_monthly.csv"); print("crypto", m.shape, list(m.columns))

for w in what:
    try: globals()[w]()
    except Exception as e: print("FAILED", w, repr(e))
