"""Where the bottleneck is: who captures the margin, price vs volume at the memory maker, and who buys NVIDIA.

Three pieces, all from SEC filings:

1. Follow the margin. Operating margin by calendar quarter for NVIDIA and Micron (10-Q/10-K
   XBRL via fct_company_quarterly). When an input is scarce, its maker's margin rises; the
   output says when Micron out-earned NVIDIA per dollar of sales, and that it has happened before.
2. Price vs volume. Micron states every year how its DRAM sales changed and how much of that was
   average selling price. Volume is implied: (1 + sales change) / (1 + price change) - 1. Growth that
   comes from price with little extra volume is what a binding supply constraint looks like.
3. Who buys NVIDIA. Direct customers at 10% or more of revenue, as NVIDIA tags them in each filing's
   XBRL. Customers are unnamed and the letters are reassigned each period, so only counts and sums
   are compared across periods.

No forecasts. Nothing here comes from Keepa.
"""
from __future__ import annotations

import math

import pandas as pd

MARGIN_TICKERS = ("NVDA", "MU")
MARGIN_SINCE = "2015-01-01"


def _q_label(ts) -> str:
    t = pd.Timestamp(ts)
    return f"Q{(t.month - 1) // 3 + 1} {t.year}"


def margins(co: pd.DataFrame | None) -> pd.DataFrame:
    """Quarterly operating and gross margin (percent) for NVIDIA and Micron, calendar quarters."""
    if co is None or co.empty:
        return pd.DataFrame()
    co = co.copy()
    for margin, part in (("operating_margin", "operating_income"), ("gross_margin", "gross_profit")):
        if margin not in co.columns:
            co[margin] = co[part] / co["revenue"] if part in co.columns else float("nan")
    if "fiscal_label" not in co.columns:
        co["fiscal_label"] = None
    m = co[co["ticker"].isin(MARGIN_TICKERS) & co["operating_margin"].notna()].copy()
    m["calendar_quarter"] = pd.to_datetime(m["calendar_quarter"])
    m = m[m["calendar_quarter"] >= MARGIN_SINCE]
    out = m[["calendar_quarter", "ticker", "fiscal_label", "operating_margin", "gross_margin", "revenue"]].copy()
    out["operating_margin"] = (out["operating_margin"].astype(float) * 100).round(1)
    out["gross_margin"] = (out["gross_margin"].astype(float) * 100).round(1)
    return out.sort_values(["calendar_quarter", "ticker"]).reset_index(drop=True)


def _change(x: pd.Series, start: int, end: int) -> float | None:
    """Episode average minus the average of the four quarters before it (None at the series start)."""
    if start < 4:
        return None
    return round(float(x.iloc[start:end + 1].mean() - x.iloc[start - 4:start].mean()), 1)


def margin_episodes(m: pd.DataFrame) -> dict:
    """Runs of quarters in which Micron's operating margin exceeded NVIDIA's, and the latest standing."""
    if m is None or m.empty:
        return {}
    w = m.pivot_table(index="calendar_quarter", columns="ticker", values="operating_margin").dropna()
    if not set(MARGIN_TICKERS) <= set(w.columns) or w.empty:
        return {}
    ahead = (w["MU"] > w["NVDA"]).to_numpy()
    idx = list(w.index)
    runs, start = [], None
    for i, a in enumerate(ahead):
        if a and start is None:
            start = i
        if start is not None and (not a or i == len(ahead) - 1):
            end = i if a else i - 1
            runs.append({"start": idx[start], "end": idx[end], "quarters": end - start + 1,
                         "start_label": _q_label(idx[start]), "end_label": _q_label(idx[end]),
                         "ongoing": bool(a and i == len(ahead) - 1),
                         "peak_gap_pp": round(float((w["MU"] - w["NVDA"]).iloc[start:end + 1].max()), 1),
                         "mu_avg": round(float(w["MU"].iloc[start:end + 1].mean()), 1),
                         "nvda_avg": round(float(w["NVDA"].iloc[start:end + 1].mean()), 1),
                         # did the gap open because Micron rose or because NVIDIA fell? vs the 4 quarters before
                         "mu_change_pp": _change(w["MU"], start, end), "nvda_change_pp": _change(w["NVDA"], start, end)})
            start = None
    last = w.index[-1]
    return {
        "latest_quarter": last, "latest_label": _q_label(last),
        "latest": {t: float(w.loc[last, t]) for t in MARGIN_TICKERS},
        "mu_ahead_now": bool(ahead[-1]),
        "episodes": runs,
        "quarters_compared": int(len(w)),
        "first_quarter": w.index[0],
    }


def dram_price_volume(asp: pd.DataFrame | None) -> pd.DataFrame:
    """Micron's DRAM revenue change split into price (stated) and volume (implied), per fiscal year.

    Log split so the two parts add up: ln(1+sales) = ln(1+price) + ln(1+volume). price_share is the
    price part's share of the revenue change; above 1 means volume fell while price carried revenue up."""
    if asp is None or asp.empty:
        return pd.DataFrame()
    f = asp[(asp["basis"] == "fy") & asp["asp_low"].notna() & asp["dram_sales_change_pct"].notna()].copy()
    if f.empty:
        return pd.DataFrame()
    rows = []
    for r in f.sort_values("fiscal_year").itertuples():
        s = 1 + r.dram_sales_change_pct / 100
        lo, hi = 1 + r.asp_low / 100, 1 + r.asp_high / 100
        mid = (lo + hi) / 2
        vol = lambda p: (s / p - 1) * 100  # noqa: E731
        ls, lp = math.log(s), math.log(mid)
        rows.append({
            "fiscal_year": int(r.fiscal_year),
            "label": f"FY{int(r.fiscal_year)}",
            "sales_change_pct": float(r.dram_sales_change_pct),
            "price_low_pct": float(r.asp_low), "price_high_pct": float(r.asp_high),
            "price_mid_pct": round((mid - 1) * 100, 1),
            # higher price -> lower implied volume, so the bounds swap
            "volume_low_pct": round(vol(hi), 1), "volume_high_pct": round(vol(lo), 1),
            "volume_mid_pct": round(vol(mid), 1),
            "price_log_pts": round(lp * 100, 1), "volume_log_pts": round((ls - lp) * 100, 1),
            "price_share": round(lp / ls, 2) if abs(ls) > 1e-9 else None,
            "phrase": getattr(r, "asp_phrase", None), "sentence": getattr(r, "sentence", None),
            "filed": getattr(r, "filed", None), "url": getattr(r, "url", None),
        })
    return pd.DataFrame(rows)


def nvda_fiscal_label(period_end, kind: str) -> str:
    """NVIDIA's fiscal year ends in late January: the quarter ending Oct 2025 is Q3 FY2026."""
    t = pd.Timestamp(period_end) + pd.Timedelta(days=15)  # nearest month end -> the month before t
    month, year = (t.month - 1, t.year) if t.month > 1 else (12, t.year - 1)
    fy = year if month == 1 else year + 1
    if kind == "year":
        return f"FY{fy}"
    return f"Q{ {4: 1, 7: 2, 10: 3, 1: 4}.get(month, 0)} FY{fy}"


def customer_concentration(cc: pd.DataFrame | None) -> pd.DataFrame:
    """NVIDIA direct customers at 10%+ of revenue, one row per reported quarter or fiscal year.

    Input: fct_nvda_customer_concentration, which already chose one filing per period; an empty
    member is that filing saying no direct customer reached 10%."""
    if cc is None or cc.empty:
        return pd.DataFrame()
    d = cc.copy()
    d["period_start"], d["period_end"] = pd.to_datetime(d["period_start"]), pd.to_datetime(d["period_end"])
    d["member"] = d["member"].fillna("")
    out = []
    for (s, e, kind), g in d.groupby(["period_start", "period_end", "period_kind"]):
        shares = sorted((float(x) for x in g.loc[g["member"] != "", "share_pct"].dropna()), reverse=True)
        top = g.iloc[0]
        out.append({"period_start": s, "period_end": e, "kind": kind, "fiscal_label": nvda_fiscal_label(e, kind),
                    "customers_10pct": len(shares), "shares_pct": shares,
                    "combined_pct": round(sum(shares), 1), "largest_pct": shares[0] if shares else None,
                    "form": top.get("form"), "filed": top.get("filed"), "url": top.get("url")})
    return pd.DataFrame(out).sort_values(["kind", "period_end"]).reset_index(drop=True)


def build(co: pd.DataFrame | None, asp: pd.DataFrame | None, cc: pd.DataFrame | None = None) -> dict:
    m = margins(co)
    return {
        "margins": m,
        "margin_summary": margin_episodes(m),
        "dram_price_volume": dram_price_volume(asp),
        "customers": customer_concentration(cc),
        "notes": [
            "Operating margin = operating income / revenue, from each company's 10-Q/10-K. Quarters are paired by the calendar "
            "quarter each fiscal quarter is assigned to, so a pair can be up to two months apart (e.g. NVIDIA May–Jul with Micron Mar–May).",
            "Micron's DRAM price change is Micron's own wording (e.g. 'approximately 180%'), kept as its range. Volume is "
            "implied as (1 + sales change) / (1 + price change) − 1; Micron's DRAM price mixes HBM and conventional DRAM.",
            "NVIDIA customer shares are direct customers (often distributors, OEMs and system integrators) at 10% or more "
            "of total revenue. NVIDIA does not name them and reuses letters each period, so shares are not tracked by customer.",
        ],
    }


__all__ = ["build", "margins", "margin_episodes", "dram_price_volume", "customer_concentration"]
