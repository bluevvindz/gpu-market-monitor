"""Generate small, structurally faithful source payloads under tests/fixtures/.

The numbers are synthetic (for tests only), but the shapes mirror the real
APIs: companyfacts with 3-month + YTD + annual facts and comparatives, a
cash-flow item reported only YTD, a 52/53-week fiscal calendar (NVIDIA-like),
an XBRL instance with segment contexts, Yahoo chart JSON, and BLS v1 JSON.
"""
import datetime as dt
import json
from pathlib import Path

FIX = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def companyfacts(cik, fye_month, quarters, capex_scale, seed):
    """quarters: list of (q_start, q_end) for 3 fiscal years, 4 per year."""
    rev, capex, gp = [], [], []
    for y in range(len(quarters) // 4):
        fy_q = quarters[4 * y:4 * y + 4]
        fy_start = fy_q[0][0]
        vals = [1000 * (seed + y) + 100 * i for i in range(4)]
        cvals = [capex_scale * (10 + y + i) for i in range(4)]
        filed_base = dt.date.fromisoformat(fy_q[0][1])
        for i, (s, e) in enumerate(fy_q):
            filed = str(dt.date.fromisoformat(e) + dt.timedelta(days=30))
            form, fp = ("10-K", "FY") if i == 3 else ("10-Q", f"Q{i+1}")
            fy = int(fy_q[3][1][:4])
            if i < 3:  # 10-Q: 3-month revenue + YTD revenue + YTD capex
                rev.append(dict(start=s, end=e, val=vals[i], fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
                gp.append(dict(start=s, end=e, val=vals[i] * 0.6, fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
                if i > 0:
                    rev.append(dict(start=fy_start, end=e, val=sum(vals[:i + 1]), fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
                capex.append(dict(start=fy_start, end=e, val=sum(cvals[:i + 1]), fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
            else:      # 10-K: annual only
                rev.append(dict(start=fy_start, end=e, val=sum(vals), fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
                capex.append(dict(start=fy_start, end=e, val=sum(cvals), fy=fy, fp=fp, form=form, filed=filed, accn=f"{cik}-{y}{i}"))
            # a comparative re-filed a year later must not double count
            if y > 0 and i == 0:
                prev = quarters[4 * (y - 1)]
                rev.append(dict(start=prev[0], end=prev[1], val=1000 * (seed + y - 1), fy=fy, fp=fp, form=form,
                                filed=filed, accn=f"{cik}-{y}{i}"))
        del filed_base
    return {"cik": cik, "entityName": "Fixture", "facts": {"us-gaap": {
        "Revenues": {"units": {"USD": rev}},
        "GrossProfit": {"units": {"USD": gp}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": capex}},
        "InventoryNet": {"units": {"USD": [dict(end=q[1], val=500 + k, fy=2025, fp="Q1", form="10-Q",
                                                 filed=q[1], accn=f"{cik}-inv{k}") for k, q in enumerate(quarters)]}},
    }}}


def cal_quarters(first_year, years):
    out = []
    for y in range(first_year, first_year + years):
        for s, e in (("01-01", "03-31"), ("04-01", "06-30"), ("07-01", "09-30"), ("10-01", "12-31")):
            out.append((f"{y}-{s}", f"{y}-{e}"))
    return out


def nvda_quarters():
    # 13-week quarters ending late Jan/Apr/Jul/Oct (synthetic 52-week years)
    out, start = [], dt.date(2023, 1, 30)
    for _ in range(12):
        end = start + dt.timedelta(days=90)
        out.append((str(start), str(end)))
        start = end + dt.timedelta(days=1)
    return out


def main():
    FIX.mkdir(parents=True, exist_ok=True)
    cf = {
        "NVDA": companyfacts(1045810, 1, nvda_quarters(), 1, 5),
        "AMD": companyfacts(2488, 12, cal_quarters(2023, 3), 1, 3),
        "INTC": companyfacts(50863, 12, cal_quarters(2023, 3), 5, 8),
        "MSFT": companyfacts(789019, 6, [(f"{s}", f"{e}") for s, e in cal_quarters(2023, 3)], 40, 9),
        "GOOGL": companyfacts(1652044, 12, cal_quarters(2023, 3), 35, 9),
        "AMZN": companyfacts(1018724, 12, cal_quarters(2023, 3), 45, 9),
        "META": companyfacts(1326801, 12, cal_quarters(2023, 3), 30, 9),
    }
    (FIX / "companyfacts.json").write_text(json.dumps(cf))

    # XBRL instance with segment + product + geography contexts and a 2-dim context to ignore
    xbrl = """<?xml version="1.0" encoding="utf-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:srt="http://fasb.org/srt/2025" xmlns:nvda="http://www.nvidia.com/20251026">
 <xbrli:context id="c-q"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="c-dc"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">nvda:DataCenterMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="c-gm"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">nvda:GamingMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="c-seg"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">nvda:ComputeAndNetworkingMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="c-geo"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="srt:StatementGeographicalAxis">country:TW</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="c-2d"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001045810</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="srt:ProductOrServiceAxis">nvda:GamingMember</xbrldi:explicitMember>
  <xbrldi:explicitMember dimension="srt:StatementGeographicalAxis">country:TW</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-07-28</xbrli:startDate><xbrli:endDate>2025-10-26</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
 <us-gaap:Revenues contextRef="c-q" unitRef="usd" decimals="-6">57006000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="c-dc" unitRef="usd" decimals="-6">51215000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="c-gm" unitRef="usd" decimals="-6">4265000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="c-seg" unitRef="usd" decimals="-6">51000000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="c-geo" unitRef="usd" decimals="-6">10000000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="c-2d" unitRef="usd" decimals="-6">1000000</us-gaap:Revenues>
 <us-gaap:GrossProfit contextRef="c-q" unitRef="usd" decimals="-6">41000000000</us-gaap:GrossProfit>
</xbrli:xbrl>"""
    (FIX / "nvda_instance.xml").write_text(xbrl)

    # Yahoo chart payload (5 trading days)
    base = int(dt.datetime(2026, 11, 23, 14, 30, tzinfo=dt.UTC).timestamp())
    ts = [base + 86400 * i for i in range(5)]
    closes = [180.0, 182.5, 179.0, 185.25, 186.0]
    (FIX / "yahoo_chart.json").write_text(json.dumps({"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": ts,
        "indicators": {"quote": [{"open": closes, "high": closes, "low": closes, "close": closes,
                                  "volume": [1e8] * 5}], "adjclose": [{"adjclose": closes}]}}], "error": None}}))
    (FIX / "stooq.csv").write_text("Date,Open,High,Low,Close,Volume\n2026-11-24,1,1,1,1.5,100\n2026-11-25,1,1,1,1.6,100\n")

    # BLS v1 payload: 26 months for 2 series + one missing series
    def series(sid, start_val, step):
        data = []
        for k in range(26):
            y, m = 2024 + (k // 12), k % 12 + 1
            data.append({"year": str(y), "period": f"M{m:02d}", "periodName": "x",
                         "value": f"{start_val + step * k:.3f}", "footnotes": [{}]})
        return {"seriesID": sid, "data": list(reversed(data))}
    (FIX / "bls.json").write_text(json.dumps({"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [
        series("CUUR0000SA0", 308.0, 0.8), series("CUUR0000SEEE01", 60.0, -0.2), {"seriesID": "CUUR0000SEEE02", "data": []}]}}))


if __name__ == "__main__":
    main()
