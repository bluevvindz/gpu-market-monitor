"""The memory squeeze: did AI's demand for memory reach gaming card prices?

Four pieces of evidence, each published with what it can and cannot show:

1. DRAM price index, chained from Micron's own 10-Q/10-K statements of its DRAM
   average-selling-price change. Quarter-over-quarter statements chain directly;
   year-over-year statements fill quarters Micron doesn't state sequentially (its 10-K
   gives no Q4-vs-Q3 change). Ranges ("mid-60%") carry through as a low/high band.
2. Retail memory kit index (Keepa, same retailer as the GPU prices), monthly. A Keepa
   statistic only: a median of per-kit indexes, never prices or listings.
3. Current-generation gaming card premium over launch MSRP, by vendor, monthly, plus
   the change per card. The RTX 5090 is reported separately: its premium is AI buyers
   bidding for 32GB cards directly, a different channel from memory costs.
4. Steam adoption pace of RTX 50 vs RTX 40 at the same age (supply, or buyers priced out).

Nothing here claims per-card cost pass-through: across a dozen cards, memory size and
price are too correlated to separate. The output says so.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

ANCHOR = (2025, 4)  # Micron FQ4 FY2025 = Jun-Aug 2025 = 100: the last quarter before the surge
# Micron fiscal quarter -> (first month, its year offset, last month, its year offset) relative to the fiscal year
FQ_MONTHS = {1: ("Sep", -1, "Nov", -1), 2: ("Dec", -1, "Feb", 0), 3: ("Mar", 0, "May", 0), 4: ("Jun", 0, "Aug", 0)}
CURRENT_GEN = ("RTX 50", "RX 9000")
AI_CHANNEL = ("NVIDIA GeForce RTX 5090",)
BASE_MONTHS = ("2025-09-01", "2025-11-30")  # card premiums before the surge reached retail
MIN_DAYS = 20  # a month with fewer priced days is shown as partial and left out of comparisons
FAMILIES = {"RTX 50": "2025-01-01", "RTX 40": "2022-10-01"}  # first desktop launch month


def fq_label(fy: int, fq: int) -> str:
    a, ya, b, yb = FQ_MONTHS[fq]
    return f"{a} {fy + ya}–{b} {fy + yb}" if ya != yb else f"{a}–{b} {fy + yb}"


def fq_mid_month(fy: int, fq: int) -> pd.Timestamp:
    """Middle month of a Micron fiscal quarter (FQ1 FY26 = Sep-Nov 2025 -> Oct 2025)."""
    return {1: pd.Timestamp(fy - 1, 10, 1), 2: pd.Timestamp(fy, 1, 1), 3: pd.Timestamp(fy, 4, 1),
            4: pd.Timestamp(fy, 7, 1)}[fq]


def _solve(eqs: list[tuple[int, int, float]], anchor: int) -> dict[int, float]:
    """Log levels from difference equations x[a] - x[b] = d, anchored at x[anchor] = 0.

    Only quarters connected to the anchor are returned. Least squares, so a consistent
    set of statements is reproduced exactly and an inconsistent one is averaged."""
    adj: dict[int, set[int]] = {}
    for a, b, _ in eqs:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    if anchor not in adj:
        return {}
    seen, todo = {anchor}, [anchor]
    while todo:
        for n in adj[todo.pop()]:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    nodes = sorted(seen)
    idx = {n: i for i, n in enumerate(nodes)}
    rows = [(a, b, d) for a, b, d in eqs if a in idx and b in idx]
    A = np.zeros((len(rows) + 1, len(nodes)))
    y = np.zeros(len(rows) + 1)
    for r, (a, b, d) in enumerate(rows):
        A[r, idx[a]], A[r, idx[b]], y[r] = 1, -1, d
    A[-1, idx[anchor]] = 1
    x = np.linalg.lstsq(A, y, rcond=None)[0]
    return {n: float(x[idx[n]]) for n in nodes}


def dram_price_index(asp: pd.DataFrame, since_fy: int = 2024) -> pd.DataFrame:
    """Quarterly DRAM ASP index (Jun-Aug 2025 = 100) from Micron's statements, with a low/high band."""
    if asp is None or asp.empty:
        return pd.DataFrame()
    q = asp[asp["basis"].isin(["qoq", "yoy"]) & asp["asp_low"].notna()].copy()
    ordinal = lambda fy, fq: int(fy) * 4 + int(fq) - 1  # noqa: E731
    out = {}
    for col in ("asp_low", "asp_mid", "asp_high"):
        eqs = [(ordinal(r.fiscal_year, r.fiscal_quarter), ordinal(r.compare_fy, r.compare_fq), math.log1p(getattr(r, col) / 100))
               for r in q.itertuples()]
        out[col] = _solve(eqs, ordinal(*ANCHOR))
    stated = {ordinal(r.fiscal_year, r.fiscal_quarter) for r in q[q["basis"] == "qoq"].itertuples()}
    stated |= {ordinal(r.compare_fy, r.compare_fq) for r in q[q["basis"] == "qoq"].itertuples()}
    rows = []
    for n, x in sorted(out["asp_mid"].items()):
        fy, fq = n // 4, n % 4 + 1
        if fy < since_fy:
            continue
        lo, hi = 100 * math.exp(out["asp_low"][n]), 100 * math.exp(out["asp_high"][n])
        qoq = q[(q["basis"] == "qoq") & (q["fiscal_year"] == fy) & (q["fiscal_quarter"] == fq)]
        rows.append({"fiscal_year": fy, "fiscal_quarter": fq, "label": fq_label(fy, fq), "month": fq_mid_month(fy, fq),
                     "index": round(100 * math.exp(x), 1), "index_low": round(min(lo, hi), 1), "index_high": round(max(lo, hi), 1),
                     "qoq_stated": qoq["asp_phrase"].iloc[0] if len(qoq) else None,
                     "qoq_low": float(qoq["asp_low"].iloc[0]) if len(qoq) else None,
                     "qoq_high": float(qoq["asp_high"].iloc[0]) if len(qoq) else None,
                     "source_url": qoq["url"].iloc[0] if len(qoq) and "url" in qoq else None,
                     "derived": n not in stated})
    return pd.DataFrame(rows)


def dram_revenue(seg_raw: pd.DataFrame) -> pd.DataFrame:
    """Micron DRAM revenue by quarter (product axis), from the segment mart."""
    if seg_raw is None or seg_raw.empty or "segment_group" not in seg_raw.columns:
        return pd.DataFrame()
    m = seg_raw[(seg_raw["ticker"] == "MU") & (seg_raw["segment_group"] == "memory_product_dram") & seg_raw["revenue"].notna()]
    if "axis_kind" in m.columns:
        m = m[m["axis_kind"] == "product"]
    m = m.sort_values("period_end").drop_duplicates("period_end", keep="last")
    return pd.DataFrame({"period_end": pd.to_datetime(m["period_end"]), "dram_revenue_usd": m["revenue"].astype(float),
                         "yoy_pct": (m["revenue_yoy"].astype(float) * 100).round(1) if "revenue_yoy" in m else None})


def kit_index(kits: pd.DataFrame, base_month: str = "2025-09-01") -> pd.DataFrame:
    """Monthly retail memory kit index (base month = 100): median of per-kit indexes.

    Each kit's monthly value is the median over days of its cheapest tracked listing."""
    if kits is None or kits.empty:
        return pd.DataFrame()
    k = kits.assign(date=pd.to_datetime(kits["price_date"]))
    k["month"] = k["date"].dt.to_period("M").dt.to_timestamp()
    m = k.groupby(["kit", "memory_type", "month"]).agg(price=("min_price_usd", "median"), days=("date", "nunique")).reset_index()
    base = m[m["month"] == pd.Timestamp(base_month)].set_index("kit")["price"]
    m = m[m["kit"].isin(base.index)]
    m["kit_index"] = m["price"] / m["kit"].map(base) * 100
    out = m.groupby("month").agg(index=("kit_index", "median"), kits=("kit", "nunique"), days=("days", "min")).reset_index()
    by_type = m.groupby(["month", "memory_type"])["kit_index"].median().unstack()
    for t in by_type.columns:
        out[f"index_{t.lower()}"] = out["month"].map(by_type[t])
    out["partial"] = out["days"] < MIN_DAYS
    return _round(out.drop(columns="days"))


def _round(df: pd.DataFrame, n: int = 1) -> pd.DataFrame:
    num = df.select_dtypes("number").columns
    return df.assign(**{c: df[c].round(n) for c in num})


def _card_month(prices: pd.DataFrame) -> pd.DataFrame:
    p = prices[prices["min_price_usd"].notna() & prices["msrp_usd"].notna()].copy()
    p["date"] = pd.to_datetime(p["price_date"])
    p["month"] = p["date"].dt.to_period("M").dt.to_timestamp()
    g = p.groupby(["gpu_model", "variant", "vendor", "generation", "msrp_usd", "month"]).agg(
        price=("min_price_usd", "median"), days=("date", "nunique")).reset_index()
    g["premium_pct"] = (g["price"] / g["msrp_usd"] - 1) * 100
    g["over_msrp_usd"] = g["price"] - g["msrp_usd"]
    return g


def gpu_premium(prices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(monthly median premium by vendor for current-gen cards, the AI-channel cards, per-card change table)."""
    if prices is None or prices.empty or "generation" not in prices.columns:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    g = _card_month(prices)
    cur = g[g["generation"].fillna("").str.contains("|".join(CURRENT_GEN)) & ~g["gpu_model"].isin(AI_CHANNEL)]
    cur = cur[cur["vendor"].isin(["NVIDIA", "AMD"])]
    by_vendor = cur.groupby(["month", "vendor"])["premium_pct"].median().unstack()
    series = by_vendor.reset_index().rename(columns={"NVIDIA": "nvidia_pct", "AMD": "amd_pct"})
    series["all_pct"] = series["month"].map(cur.groupby("month")["premium_pct"].median())
    series["cards"] = series["month"].map(cur.groupby("month").size())
    series["partial"] = series["month"].map(cur.groupby("month")["days"].median() < MIN_DAYS)
    series = _round(series[series["month"] >= "2025-03-01"])

    ai = g[g["gpu_model"].isin(AI_CHANNEL) & (g["month"] >= "2025-03-01")][
        ["month", "gpu_model", "variant", "msrp_usd", "price", "premium_pct", "over_msrp_usd", "days"]]
    ai = _round(ai, 0)

    complete = cur[cur["days"] >= MIN_DAYS]
    late_months = sorted(complete["month"].unique())[-2:]
    base = complete[complete["month"].between(*BASE_MONTHS)].groupby(["gpu_model", "variant"])[["premium_pct", "over_msrp_usd"]].mean()
    late = complete[complete["month"].isin(late_months)].groupby(["gpu_model", "variant"])[["premium_pct", "over_msrp_usd"]].mean()
    info = cur.drop_duplicates(["gpu_model", "variant"]).set_index(["gpu_model", "variant"])[["vendor", "msrp_usd"]]
    t = info.join(base.add_suffix("_base"), how="inner").join(late.add_suffix("_late"), how="inner").reset_index()
    t["gb"] = t["variant"].str.extract(r"(\d+)")[0].astype(float)
    t["gb_per_100usd"] = t["gb"] / t["msrp_usd"] * 100
    t["change_pp"] = t["premium_pct_late"] - t["premium_pct_base"]
    t["change_usd"] = t["over_msrp_usd_late"] - t["over_msrp_usd_base"]
    t["card"] = t["gpu_model"].str.replace(r"^(NVIDIA GeForce|AMD Radeon) ", "", regex=True) + " " + t["variant"]
    t.attrs["late_months"] = [pd.Timestamp(m).strftime("%Y-%m") for m in late_months]
    late_attr = t.attrs["late_months"]
    t = _round(t.sort_values("change_pp", ascending=False))
    t.attrs["late_months"] = late_attr
    return series, ai, t


def card_fit(t: pd.DataFrame) -> dict:
    """How much of the per-card rise memory intensity explains, and whether it can be told apart from price."""
    out: dict = {"n_cards": int(len(t))}
    if len(t) < 6:
        return out
    import statsmodels.api as sm
    f = sm.OLS(t["change_pp"], sm.add_constant(t[["gb_per_100usd"]])).fit(cov_type="HC1")
    out.update(pp_per_gb_per_100usd=round(float(f.params["gb_per_100usd"]), 1), p_value=round(float(f.pvalues["gb_per_100usd"]), 3),
               r2=round(float(f.rsquared), 2))
    both = sm.OLS(t["change_usd"], sm.add_constant(t[["gb", "msrp_usd"]])).fit(cov_type="HC1")
    out.update(usd_per_gb_controlling_price=round(float(both.params["gb"]), 1), p_value_gb_controlling_price=round(float(both.pvalues["gb"]), 3),
               gb_msrp_correlation=round(float(t["gb"].corr(t["msrp_usd"])), 2))
    out["separable"] = bool(out["p_value_gb_controlling_price"] < 0.05)
    pairs = []
    for model, g in t.groupby("gpu_model"):
        if len(g) == 2:
            hi, lo = g.sort_values("gb").iloc[1], g.sort_values("gb").iloc[0]
            pairs.append({"gpu_model": model, "extra_gb": float(hi.gb - lo.gb),
                          "extra_rise_usd": round(float(hi.change_usd - lo.change_usd), 0),
                          "usd_per_extra_gb": round(float((hi.change_usd - lo.change_usd) / (hi.gb - lo.gb)), 1)})
    out["same_chip_pairs"] = pairs
    return out


def steam_adoption(model_share: pd.DataFrame, glitches: set[str]) -> tuple[pd.DataFrame, dict]:
    """Desktop share of each family by months since launch, and its average monthly gain in year 1 vs year 2."""
    if model_share is None or model_share.empty:
        return pd.DataFrame(), {}
    s = model_share.copy()
    s["month"] = pd.to_datetime(s["month"])
    if "is_laptop" in s.columns:
        s = s[~s["is_laptop"].fillna(False).astype(bool)]
    rows = []
    for fam, launch in FAMILIES.items():
        f = s[s["gpu_model"].str.contains(fam, regex=False)].groupby("month")["share_pct"].sum().reset_index()
        f = f[~f["month"].dt.strftime("%Y-%m").isin(glitches)]
        L = pd.Timestamp(launch)
        f["months_since_launch"] = (f["month"].dt.year - L.year) * 12 + f["month"].dt.month - L.month
        rows.append(f.assign(family=fam))
    df = pd.concat(rows)
    df = df[df["months_since_launch"].between(0, 36)]
    pace = {}
    for fam, g in df.groupby("family"):
        for name, (a, b) in {"months_1_12": (1, 12), "months_13_24": (13, 24)}.items():
            w = g[g["months_since_launch"].between(a, b)]
            if len(w) >= 6:
                pace.setdefault(fam, {})[name] = round(float(np.polyfit(w["months_since_launch"], w["share_pct"], 1)[0]), 2)
                pace[fam][name + "_n"] = int(len(w))
    return df.sort_values(["family", "month"])[["family", "month", "months_since_launch", "share_pct"]].round({"share_pct": 2}), pace


def lag_test(gpu: pd.DataFrame, kits: pd.DataFrame, max_lag: int = 6, min_n: int = 18) -> dict:
    """Do memory kit price changes lead GPU premium changes? Correlation of monthly changes by lag.

    Exploratory: overlapping months and a single shock make this weak, and the output says so."""
    out: dict = {"conclusive": False, "min_months": min_n}
    if gpu is None or gpu.empty or kits is None or kits.empty:
        out["note"] = "Needs monthly memory kit prices; the first kit history arrives with the next Keepa run."
        return out
    a = gpu[~gpu["partial"]].set_index("month")["all_pct"].diff()
    b = np.log(kits[~kits["partial"]].set_index("month")["index"]).diff() * 100
    res = []
    for lag in range(0, max_lag + 1):
        j = pd.concat([a, b.shift(lag, freq="MS")], axis=1, keys=["gpu", "mem"]).dropna()
        if len(j) >= 8:
            res.append({"lag_months": lag, "corr": round(float(j["gpu"].corr(j["mem"])), 2), "n": int(len(j))})
    out["by_lag"] = res
    if res:
        best = max(res, key=lambda r: r["corr"])
        n = best["n"]
        # Fisher z, then a Bonferroni correction for having picked the best of the lags tried
        z = math.atanh(max(min(best["corr"], 0.999), -0.999)) * math.sqrt(max(n - 3, 1))
        p = min(1.0, math.erfc(abs(z) / math.sqrt(2)) * len(res))
        out.update(best_lag_months=best["lag_months"], best_corr=best["corr"], n_months=n, p_value=round(p, 3))
        out["conclusive"] = bool(n >= min_n and p < 0.05 and best["corr"] > 0)
    out["note"] = ("Correlation of month-to-month changes, memory kit prices leading GPU premiums by 0-6 months. "
                   "A clear lead is consistent with memory costs feeding card prices, not proof of it.")
    return out


def headline(dram: pd.DataFrame, gpu: pd.DataFrame) -> dict:
    """The numbers the page's headline sentence is built from, all computed here."""
    h: dict = {}
    if dram is not None and not dram.empty:
        anchor = dram[(dram["fiscal_year"] == ANCHOR[0]) & (dram["fiscal_quarter"] == ANCHOR[1])]
        peak = dram[~dram["derived"]].sort_values(["fiscal_year", "fiscal_quarter"]).iloc[-1]
        if len(anchor):
            months = (fq_mid_month(int(peak.fiscal_year), int(peak.fiscal_quarter)) - anchor["month"].iloc[0]).days / 30.4
            h.update(dram_from=anchor["label"].iloc[0], dram_to=peak["label"], dram_multiple=round(float(peak["index"]) / 100, 1),
                     dram_multiple_low=round(float(peak["index_low"]) / 100, 1), dram_multiple_high=round(float(peak["index_high"]) / 100, 1),
                     dram_months=int(round(months)))
    if gpu is not None and not gpu.empty:
        g = gpu[~gpu["partial"]]
        base = g[g["month"].between(*BASE_MONTHS)]
        last = g.iloc[-1]
        h.update(gpu_base_pct=round(float(base["all_pct"].mean()), 0) if len(base) else None,
                 gpu_latest_pct=round(float(last["all_pct"]), 0), gpu_latest_month=pd.Timestamp(last["month"]).strftime("%Y-%m"),
                 nvidia_latest_pct=round(float(last.get("nvidia_pct")), 0) if pd.notna(last.get("nvidia_pct")) else None,
                 amd_latest_pct=round(float(last.get("amd_pct")), 0) if pd.notna(last.get("amd_pct")) else None)
        jump = g[g["all_pct"] >= (h.get("gpu_base_pct") or 0) + 10]
        jump = jump[jump["month"] > BASE_MONTHS[1]]
        if len(jump):
            h["gpu_first_step_month"] = pd.Timestamp(jump["month"].iloc[0]).strftime("%Y-%m")
    return h


def build(asp, seg_raw, kits, prices, model_share, glitches) -> dict:
    dram = dram_price_index(asp)
    series, ai, cards = gpu_premium(prices)
    kidx = kit_index(kits)
    adoption, pace = steam_adoption(model_share, glitches)
    statements = pd.DataFrame()
    if asp is not None and not asp.empty:
        statements = asp[asp["basis"].isin(["qoq", "fy"])].sort_values(["fiscal_year", "fiscal_quarter"], ascending=False)
        statements = statements[statements["fiscal_year"] >= 2025][
            ["fiscal_year", "fiscal_quarter", "basis", "asp_phrase", "asp_low", "asp_high", "sentence", "form", "filed", "url"]]
        statements = statements.assign(label=[fq_label(r.fiscal_year, r.fiscal_quarter) if r.fiscal_quarter else f"Fiscal {r.fiscal_year}"
                                              for r in statements.itertuples()])
    return {
        "headline": headline(dram, series),
        "dram_index": dram,
        "dram_revenue": dram_revenue(seg_raw),
        "memory_kits": kidx,
        "gpu_premium": series,
        "ai_channel": ai,
        "cards": cards.drop(columns=["gpu_model"], errors="ignore"),
        "card_window": {"base": list(BASE_MONTHS), "late": cards.attrs.get("late_months", [])},
        "card_fit": card_fit(cards) if len(cards) else {},
        "steam_adoption": adoption,
        "steam_pace": pace,
        "lag_test": lag_test(series, kidx),
        "micron_statements": statements,
        "notes": [
            "DRAM index: Micron's stated DRAM average-selling-price changes, chained; Jun-Aug 2025 = 100. Band = Micron's own ranges.",
            "Micron's ASP mixes HBM and conventional DRAM, so it tracks the price Micron gets, not a spot or contract quote.",
            "GPU premium: each RTX 50 / RX 9000 card's cheapest Amazon.com listing per day vs launch MSRP, monthly median, then median across cards. RTX 5090 shown separately.",
            "Supply-cut reports for GeForce are unconfirmed by NVIDIA and are shown only as reports.",
        ],
    }
