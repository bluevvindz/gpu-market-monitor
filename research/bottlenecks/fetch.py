"""Research-only fetcher (bottleneck study). Writes derived files to research/bottlenecks/data/.
Sources: TWSE MOPS monthly revenue (public mandatory disclosure), SEC EDGAR filings (public),
Coin Metrics community API (aggregated to monthly; raw daily rows are not stored)."""
import io, json, os, re, sys, time, html
import pandas as pd, requests

OUT = os.path.join(os.path.dirname(__file__), "data"); os.makedirs(OUT, exist_ok=True)
UA = os.environ.get("SEC_USER_AGENT") or "gmm-research research@example.org"
S = requests.Session(); S.headers["User-Agent"] = UA
STAGES = os.path.join(os.path.dirname(__file__), "stages.txt")
what = sys.argv[1:] or (open(STAGES).read().split() if os.path.exists(STAGES) else ["tw", "sec", "crypto"])

TW = {"2330":"TSMC","2317":"Hon Hai","2382":"Quanta","3231":"Wistron","6669":"Wiwynn","2356":"Inventec",
      "2357":"ASUS","2376":"Gigabyte","2377":"MSI","3037":"Unimicron","8046":"Nan Ya PCB","3189":"Kinsus",
      "3711":"ASE","2449":"King Yuan","3661":"Alchip","3443":"GUC","2308":"Delta","2059":"King Slide",
      "2383":"Elite Material","2368":"Gold Circuit","3017":"AVC","3324":"Auras","5274":"ASPEED","3533":"Lotes",
      "3665":"BizLink","2345":"Accton","6274":"Taiwan Union Tech","2454":"MediaTek","2303":"UMC","2408":"Nanya Tech",
      "3260":"ADATA","2344":"Winbond","8299":"Phison","6515":"WinWay","6223":"MPI","3008":"Largan"}

def tw():
    rows, log = [], []
    fails = 0
    yrs = [int(x) for x in os.environ.get("TW_YEARS", "").split()] or list(range(2010, 2027))
    for y in yrs:
        for m in range(1, 13):
            if (y, m) > (2026, 11): break
            for mkt in ("sii", "otc"):
                got = False
                for suf in ("_0.html", ".html"):
                    url = f"https://mopsov.twse.com.tw/nas/t21/{mkt}/t21sc03_{y-1911}_{m}{suf}"
                    try:
                        r = S.get(url, timeout=45)
                    except Exception as e:
                        log.append(f"{url} ERR {e}"); fails += 1
                        if fails > 15 and not rows: raise RuntimeError("MOPS unreachable: " + "; ".join(log[-3:]))
                        continue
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
                    got = True; log.append(f"{url} ok"); print(url, "ok", flush=True); break
                time.sleep(0.6)
    df = pd.DataFrame(rows).drop_duplicates(["code", "month"])
    tag = "_".join(map(str, yrs)) if os.environ.get("TW_YEARS") else "all"
    df.to_csv(f"{OUT}/tw_monthly_revenue_{tag}.csv", index=False)
    open(f"{OUT}/tw_fetch_log_{tag}.txt", "w").write("\n".join(log))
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


TERMS = {"supply_constrained": r"supply[- ]constrain", "demand_exceeds_supply": r"demand (?:exceed|outpac)\w* supply|demand (?:is |was |remains |continues to be )?(?:greater|higher) than (?:our )?supply",
         "capacity": r"capacity", "cowos": r"CoWoS", "hbm": r"\bHBM", "shortage": r"shortage", "lead_time": r"lead[- ]times?",
         "allocation": r"allocat", "excess_inventory": r"excess inventor", "channel_inventory": r"channel inventor",
         "crypto": r"crypto|mining", "power": r"\bpower (?:availab|constrain|capacity)|data center capacity", "rare_earth": r"rare earth|gallium|germanium"}

def sectext():
    """Count supply/demand language per filing (10-K, 10-Q, and 8-K earnings exhibits) for NVDA, AMD."""
    out = []
    for cik, tic in (("1045810", "NVDA"), ("2488", "AMD")):
        sub = S.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", timeout=30).json()
        recs = [sub["filings"]["recent"]]
        for f in sub["filings"].get("files", []):
            recs.append(S.get("https://data.sec.gov/submissions/" + f["name"], timeout=30).json())
        for rec in recs:
            for form, acc, doc, date, rd, items in zip(rec["form"], rec["accessionNumber"], rec["primaryDocument"], rec["filingDate"], rec["reportDate"], rec.get("items", [""] * len(rec["form"]))):
                if date < "2013-01-01": continue
                docs = []
                base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/"
                if form in ("10-K", "10-Q"): docs = [base + doc]
                elif form == "8-K" and "2.02" in (items or ""):
                    try:
                        idx = S.get(base + "index.json", timeout=30).json()
                        docs = [base + i["name"] for i in idx["directory"]["item"] if re.search(r"(ex99|ex-99|exhibit99|ex_99)", i["name"], re.I) and i["name"].endswith((".htm", ".html", ".txt"))]
                    except Exception as e: print("idx ERR", acc, e)
                for u in docs:
                    time.sleep(0.15)
                    try: t = S.get(u, timeout=60).text
                    except Exception as e: print("ERR", u, e); continue
                    t = html.unescape(re.sub(r"<[^>]+>", " ", t)); t = re.sub(r"\s+", " ", t)
                    row = {"ticker": tic, "form": form, "filed": date, "report_date": rd, "url": u, "words": len(t.split())}
                    for k, pat in TERMS.items(): row[k] = len(re.findall(pat, t, re.I if k != "cowos" else 0))
                    ctx = [m for m in re.finditer(r"[^.]{0,300}(?:supply[- ]constrain|demand (?:exceed|outpac)|CoWoS|HBM|shortage)[^.]{0,300}\.", t)]
                    row["examples"] = " || ".join(c.group(0).strip() for c in ctx[:4])[:3000]
                    out.append(row)
    pd.DataFrame(out).to_csv(f"{OUT}/sec_supply_language.csv", index=False); print("sectext rows", len(out))

def facts():
    """Selected XBRL facts for NVDA/AMD (supply commitments, inventory, prepaid supply)."""
    keep = re.compile(r"(Purchase|Obligation|Commitment|Inventor|Prepaid|SupplyAgreement|Capacity|Revenue|Customer)", re.I)
    out = []
    for cik, tic in (("1045810", "NVDA"), ("2488", "AMD")):
        j = S.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json", timeout=60).json()
        for ns, concepts in j["facts"].items():
            for c, body in concepts.items():
                if not keep.search(c): continue
                for unit, vals in body["units"].items():
                    for v in vals:
                        out.append({"ticker": tic, "concept": f"{ns}:{c}", "unit": unit, "start": v.get("start"), "end": v["end"],
                                    "val": v["val"], "form": v.get("form"), "filed": v.get("filed"), "fp": v.get("fp"), "fy": v.get("fy")})
    pd.DataFrame(out).to_csv(f"{OUT}/sec_selected_facts.csv.gz", index=False); print("facts rows", len(out))

def tsmc6k():
    """TSMC 6-K exhibits: sentences on platform mix (HPC %), CoWoS / advanced packaging, capacity."""
    out = []
    sub = S.get("https://data.sec.gov/submissions/CIK0001046179.json", timeout=30).json()
    recs = [sub["filings"]["recent"]] + [S.get("https://data.sec.gov/submissions/" + f["name"], timeout=30).json() for f in sub["filings"].get("files", [])]
    for rec in recs:
        for form, acc, date in zip(rec["form"], rec["accessionNumber"], rec["filingDate"]):
            if form != "6-K" or date < "2016-01-01" or date[5:7] not in ("01", "04", "07", "10"): continue
            base = f"https://www.sec.gov/Archives/edgar/data/1046179/{acc.replace('-','')}/"
            try: idx = S.get(base + "index.json", timeout=30).json()
            except Exception as e: print("idx ERR", acc, e); continue
            for i in idx["directory"]["item"]:
                if not i["name"].lower().endswith((".htm", ".html", ".txt")) or i["name"].endswith("-index.html"): continue
                time.sleep(0.15)
                try: t = S.get(base + i["name"], timeout=60).text
                except Exception: continue
                t = html.unescape(re.sub(r"<[^>]+>", " ", t)); t = re.sub(r"\s+", " ", t)
                for m in re.finditer(r"[^.]{0,250}(?:HPC|High Performance Computing|CoWoS|advanced packaging|AI accelerator|[Ww]afer shipments|12-inch equivalent|capacity utilization|[Uu]tilization rate)[^.]{0,250}\.", t):
                    out.append({"filed": date, "url": base + i["name"], "sentence": m.group(0).strip()[:600]})
    pd.DataFrame(out).drop_duplicates(["filed", "sentence"]).to_csv(f"{OUT}/tsmc_6k_sentences.csv", index=False); print("tsmc6k", len(out))

def xbrlcc():
    """NVDA customer-concentration facts from each 10-Q/10-K XBRL instance (all dimensions kept)."""
    from lxml import etree
    import io
    X = "http://www.xbrl.org/2003/instance"; XD = "http://xbrl.org/2006/xbrldi"
    out = []
    sub = S.get("https://data.sec.gov/submissions/CIK0001045810.json", timeout=30).json()
    recs = [sub["filings"]["recent"]] + [S.get("https://data.sec.gov/submissions/" + f["name"], timeout=30).json() for f in sub["filings"].get("files", [])]
    for rec in recs:
        for form, acc, date in zip(rec["form"], rec["accessionNumber"], rec["filingDate"]):
            if form not in ("10-Q", "10-K") or date < "2018-01-01": continue
            base = f"https://www.sec.gov/Archives/edgar/data/1045810/{acc.replace('-','')}/"
            try:
                items = S.get(base + "index.json", timeout=30).json()["directory"]["item"]
                names = [i["name"] for i in items]
                inst = [n for n in names if n.lower().endswith("_htm.xml")] or [n for n in names if n.endswith(".xml") and not re.search(r"_(cal|def|lab|pre|ref)\.xml$", n) and n != "FilingSummary.xml"]
                time.sleep(0.2)
                root = etree.parse(io.BytesIO(S.get(base + inst[0], timeout=90).content), etree.XMLParser(huge_tree=True, recover=True)).getroot()
            except Exception as e:
                print("ERR", acc, repr(e)[:150]); continue
            ctx = {}
            for c in root.iter(f"{{{X}}}context"):
                per = c.find(f"{{{X}}}period")
                dims = ";".join(f"{m.get('dimension')}={(m.text or '').strip()}" for m in c.iter(f"{{{XD}}}explicitMember"))
                ctx[c.get("id")] = (per.findtext(f"{{{X}}}startDate"), per.findtext(f"{{{X}}}endDate"), dims)
            n = 0
            for el in root.iter():
                if not isinstance(el.tag, str) or "Concentration" not in el.tag: continue
                s0, e0, dims = ctx.get(el.get("contextRef"), (None, None, ""))
                out.append({"filed": date, "form": form, "accn": acc, "concept": el.tag.split("}")[-1], "start": s0, "end": e0,
                            "dims": dims, "val": (el.text or "").strip()[:40]}); n += 1
            print(date, form, inst[0], n, flush=True)
    pd.DataFrame(out).to_csv(f"{OUT}/nvda_xbrl_concentration.csv", index=False); print("xbrlcc rows", len(out))

def cccheck():
    """Run the site's NVIDIA customer parser (copied) over every NVDA 10-Q/10-K since 2018."""
    sys.path.insert(0, os.path.dirname(__file__))
    import nvda_customers_copy as nc
    out = []
    sub = S.get("https://data.sec.gov/submissions/CIK0001045810.json", timeout=30).json()
    recs = [sub["filings"]["recent"]] + [S.get("https://data.sec.gov/submissions/" + f["name"], timeout=30).json() for f in sub["filings"].get("files", [])]
    for rec in recs:
        for form, acc, date, rd in zip(rec["form"], rec["accessionNumber"], rec["filingDate"], rec["reportDate"]):
            if form not in ("10-Q", "10-K") or date < "2018-01-01": continue
            base = f"https://www.sec.gov/Archives/edgar/data/1045810/{acc.replace('-','')}/"
            try:
                names = [i["name"] for i in S.get(base + "index.json", timeout=30).json()["directory"]["item"]]
                inst = [n for n in names if n.lower().endswith("_htm.xml")] or [n for n in names if n.endswith(".xml") and not re.search(r"_(cal|def|lab|pre|ref)\.xml$", n) and n != "FilingSummary.xml"]
                time.sleep(0.2)
                rows = nc.parse_instance(S.get(base + inst[0], timeout=90).content, rd, form)
            except Exception as e:
                print("ERR", acc, repr(e)[:150]); continue
            for r in rows:
                if (acc, r["member"]) in nc.KNOWN_MISTAGS: continue
                out.append({**r, "accn": acc, "form": form, "filed": date, "report_date": rd})
            print(date, form, rd, len(rows), flush=True)
    pd.DataFrame(out).to_csv(f"{OUT}/nvda_customers_check.csv", index=False); print("cccheck rows", len(out))

def probe():
    for url in ["https://mopsov.twse.com.tw/nas/t21/sii/t21sc03_113_1_0.html", "https://mops.twse.com.tw/nas/t21/sii/t21sc03_113_1_0.html",
                "https://mopsov.twse.com.tw/server-java/FileDownLoad?step=9&filePath=/home/html/nas/t21/sii/&fileName=t21sc03_113_1.csv",
                "https://openapi.twse.com.tw/v1/opendata/t187ap05_L", "https://www.twse.com.tw/", "https://mopsov.twse.com.tw/mops/web/t21sc04_ifrs"]:
        t0 = time.time()
        try:
            r = S.get(url, timeout=20); print(url, r.status_code, len(r.content), round(time.time()-t0, 1), r.content[:200], flush=True)
        except Exception as e: print(url, "ERR", repr(e)[:200], round(time.time()-t0, 1), flush=True)

for w in what:
    try: globals()[w]()
    except Exception as e: print("FAILED", w, repr(e))
