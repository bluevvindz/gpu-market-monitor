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

import re

import pandas as pd

from gmm.sources.micron_dram import _adjacent, phrase_bounds



def bits_stated(sentence) -> tuple[str | None, float | None, float | None]:
    """Micron's own wording for its DRAM bit-shipment change, and our numeric reading of it.

    Forms: "a mid-20% range increase in bit shipments", "growth in bit shipments in the high-20% range",
    "decreases in bit shipments in the high-single-digit percent range"."""
    if not isinstance(sentence, str):
        return None, None, None
    for clause in re.split(r",?\s+(?:partially offset by|and|as well as)\s+|;\s*|primarily due to\s+", sentence):
        if "bit shipment" not in clause.lower():
            continue
        after = re.search(r"bit shipments\s+in\s+the\s+(.+?range)", clause, re.I)
        before = re.search(r"(.{0,60}?)\b(increases?|decreases?|declines?|growth)\s+in\s+bit shipments", clause, re.I)
        if not before:
            continue
        word = before.group(2).lower()
        phrase = after.group(1) if after else (_adjacent(before.group(1)) or "")
        bounds = phrase_bounds(phrase) if phrase else None
        if not bounds:
            return (phrase.strip() or None), None, None
        sign = -1 if word.startswith(("decrease", "decline")) else 1
        lo, hi = sorted((sign * bounds[0], sign * bounds[1]))
        return phrase.strip(" ,"), lo, hi
    return None, None, None
    for i, rx in enumerate(_BITS):
        m = rx.search(sentence)
        if m:
            phrase, word = (m.group(1), m.group(2)) if i == 0 else (m.group(2), m.group(1))
            b = phrase_bounds(phrase)
            if not b:
                return phrase.strip(), None, None
            sign = -1 if word.lower().startswith(("decrease", "decline")) else 1
            lo, hi = sorted((sign * b[0], sign * b[1]))
            return phrase.strip(), lo, hi
    return None, None, None

MARGIN_TICKERS = ("NVDA", "MU")
MARGIN_SINCE = "2010-01-01"


def _q_label(ts) -> str:
    t = pd.Timestamp(ts)
    return f"Q{(t.month - 1) // 3 + 1} {t.year}"


def stated_clause(sentence, topic: str) -> str | None:
    """Micron's own words about one driver, copied from its sentence: the clause naming the topic.

    'Sales ... increased 252% primarily due to an approximate 180% increase in average selling prices and ...'
    with topic 'average selling price' -> 'an approximate 180% increase in average selling prices'."""
    if not isinstance(sentence, str):
        return None
    tail = re.split(r"\bdue to\s+", sentence, maxsplit=1)[-1]
    for clause in re.split(r",?\s+(?:partially offset by|and|as well as)\s+|;\s*", tail):
        if topic in clause.lower():
            return clause.strip().rstrip(".").strip() or None
    return None


def margins(co: pd.DataFrame | None) -> pd.DataFrame:
    """Quarterly operating and gross margin (percent), NVIDIA's quarters each paired with Micron's nearest one.

    Each NVIDIA quarter is matched with the Micron quarter whose end date is closest (about a month apart;
    matching by calendar-quarter bucket would put them about two months apart). Both rows carry NVIDIA's
    calendar quarter as the x value, and their own fiscal labels and period ends."""
    if co is None or co.empty or "period_end" not in co.columns:
        return pd.DataFrame()
    co = co.copy()
    for margin, part in (("operating_margin", "operating_income"), ("gross_margin", "gross_profit")):
        if margin not in co.columns:
            co[margin] = co[part] / co["revenue"] if part in co.columns else float("nan")
    if "fiscal_label" not in co.columns:
        co["fiscal_label"] = None
    co["period_end"] = pd.to_datetime(co["period_end"])
    co["calendar_quarter"] = pd.to_datetime(co["calendar_quarter"])
    cols = ["period_end", "calendar_quarter", "fiscal_label", "operating_margin", "gross_margin"]
    nv = co[(co["ticker"] == "NVDA") & co["operating_margin"].notna()][cols].sort_values("period_end")
    mu = co[(co["ticker"] == "MU") & co["operating_margin"].notna()][cols].sort_values("period_end")
    if nv.empty or mu.empty:
        return pd.DataFrame()
    mu = mu.rename(columns={c: f"mu_{c}" for c in cols}).assign(period_end=mu["period_end"].to_numpy())
    pair = pd.merge_asof(nv, mu, on="period_end", direction="nearest", tolerance=pd.Timedelta(days=50)).dropna(subset=["mu_operating_margin"])
    pair = pair.drop_duplicates("mu_period_end", keep="last")  # one Micron quarter is never used twice
    pair = pair[pair["calendar_quarter"] >= MARGIN_SINCE]
    rows = []
    for r in pair.itertuples():
        rows.append({"calendar_quarter": r.calendar_quarter, "ticker": "NVDA", "fiscal_label": r.fiscal_label, "period_end": r.period_end,
                     "operating_margin": r.operating_margin, "gross_margin": r.gross_margin})
        rows.append({"calendar_quarter": r.calendar_quarter, "ticker": "MU", "fiscal_label": r.mu_fiscal_label, "period_end": r.mu_period_end,
                     "operating_margin": r.mu_operating_margin, "gross_margin": r.mu_gross_margin})
    out = pd.DataFrame(rows)
    out["operating_margin"] = (out["operating_margin"].astype(float) * 100).round(1)
    out["gross_margin"] = (out["gross_margin"].astype(float) * 100).round(1)
    return out.sort_values(["calendar_quarter", "ticker"]).reset_index(drop=True)


def _change(x: pd.Series, start: int, end: int) -> float | None:
    """Episode average minus the average of the four calendar quarters before it.

    None at the series start, or when fewer than three of those four quarters have a paired value."""
    if start < 4 or x.iloc[start - 4:start].notna().sum() < 3:
        return None
    return round(float(x.iloc[start:end + 1].mean() - x.iloc[start - 4:start].mean()), 1)


def margin_episodes(m: pd.DataFrame) -> dict:
    """Runs of quarters in which Micron's operating margin exceeded NVIDIA's, and the latest standing."""
    if m is None or m.empty:
        return {}
    w = m.pivot_table(index="calendar_quarter", columns="ticker", values="operating_margin").dropna()
    if not set(MARGIN_TICKERS) <= set(w.columns) or w.empty:
        return {}
    paired = len(w)
    # every calendar quarter in the span, so a quarter with no pair breaks a run instead of being skipped over
    full = pd.date_range(pd.Timestamp(w.index[0]), pd.Timestamp(w.index[-1]), freq="QS")
    w.index = pd.to_datetime(w.index)
    w = w.reindex(full)
    gaps = [_q_label(t) for t in w.index[w["MU"].isna() | w["NVDA"].isna()]]
    ahead = (w["MU"] > w["NVDA"]).to_numpy()  # False where a quarter is missing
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
    at = m[pd.to_datetime(m["calendar_quarter"]) == last].set_index("ticker")
    return {
        "latest_fiscal": {t: at.loc[t, "fiscal_label"] for t in MARGIN_TICKERS if t in at.index},
        # Each company's own quarter end: the paired quarters end weeks apart (audit 12).
        "latest_period_end": {t: str(pd.Timestamp(at.loc[t, "period_end"]).date()) for t in MARGIN_TICKERS
                              if t in at.index and "period_end" in at.columns and pd.notna(at.loc[t, "period_end"])},
        "latest_gross": {t: float(at.loc[t, "gross_margin"]) for t in MARGIN_TICKERS if t in at.index and pd.notna(at.loc[t, "gross_margin"])},
        "latest_quarter": last, "latest_label": _q_label(last),
        "latest": {t: float(w.loc[last, t]) for t in MARGIN_TICKERS},
        "mu_ahead_now": bool(ahead[-1]),
        "episodes": runs,
        "quarters_compared": int(paired),
        "first_quarter": w.index[0],
        "missing_quarters": gaps,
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
            "price_words": stated_clause(getattr(r, "sentence", None), "average selling price"),
            "bits_words": stated_clause(getattr(r, "sentence", None), "bit shipment"),
            **dict(zip(("bits_phrase", "bits_low_pct", "bits_high_pct"), bits_stated(getattr(r, "sentence", None)))),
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
            "Operating margin = operating income / revenue, from each company's 10-Q/10-K. Each NVIDIA quarter is paired with the "
            "Micron quarter ending nearest to it, about a month apart (NVIDIA's May–Jul 2026 quarter with Micron's Jun–Aug 2026). "
            "Quarters are labelled by the calendar quarter NVIDIA's fiscal quarter is assigned to.",
            "Micron's DRAM price and bit-shipment changes are Micron's own wording. To estimate how much of revenue growth came from "
            "price, we read each phrase as a range (e.g. 'mid-20% range' = 24–26%) and split revenue growth on a log scale using the middle of the price range.",
            "NVIDIA customer shares are direct customers (often distributors, OEMs and system integrators) at 10% or more "
            "of total revenue. NVIDIA does not name them and reuses letters each period, so shares are not tracked by customer.",
        ],
    }


__all__ = ["build", "margins", "margin_episodes", "dram_price_volume", "customer_concentration"]
