"""The memory squeeze: did AI's demand for memory reach gaming card prices?

Four pieces of evidence, each published with what it can and cannot show:

1. DRAM price index, chained from Micron's own 10-Q/10-K statements of its DRAM
   average-selling-price change. Quarter-over-quarter statements chain directly;
   year-over-year statements fill quarters Micron doesn't state sequentially (its 10-K
   gives no Q4-vs-Q3 change). Ranges ("mid-60%") carry through as a low/high band.
2. Retail indexes for desktop memory kits and, as a control, desktop CPUs (Keepa, same
   retailer as the GPU prices), monthly. Keepa statistics only: medians of per-product
   indexes, never prices or listings.
3. Current-generation gaming card premium over launch MSRP, by vendor, monthly, plus
   the change per card. The RTX 5090 is reported separately: its rise is consistent with
   AI builders buying it (reported, not measured), a different channel from memory costs.
Steam adoption by generation lives on the share page (analytics/run.py), one definition for the site.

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
LAUNCH_MONTHS = 2  # a card's launch premium: the average of its first two full months on sale
MIN_DAYS = 20  # a month with fewer priced days is shown as partial and left out of comparisons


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


def control_index(controls: pd.DataFrame, base_month: str = "2025-09-01") -> pd.DataFrame:
    """Monthly retail indexes (base month = 100) for desktop memory kits and, as a control, desktop CPUs.

    Each product's monthly value is the median over days of its cheapest tracked listing; a group's index
    is the median of its products' indexes. CPUs sell through the same retailer and channel but have no
    graphics memory (they don't test tariffs: different classification). Keepa statistic only: no prices or listings."""
    if controls is None or controls.empty:
        return pd.DataFrame()
    k = controls.assign(date=pd.to_datetime(controls["price_date"]))
    k["month"] = k["date"].dt.to_period("M").dt.to_timestamp()
    k["group"] = np.where(k["product_type"].eq("CPU"), "cpu", "memory")
    m = k.groupby(["product", "group", "month"]).agg(price=("min_price_usd", "median"), days=("date", "nunique")).reset_index()
    base = m[(m["month"] == pd.Timestamp(base_month)) & (m["days"] >= MIN_DAYS)].set_index("product")["price"]
    m = m[m["product"].isin(base.index) & (m["days"] >= MIN_DAYS)]
    m["idx"] = m["price"] / m["product"].map(base) * 100
    out = m.pivot_table(index="month", columns="group", values="idx", aggfunc="median").add_suffix("_index")
    n = m.pivot_table(index="month", columns="group", values="product", aggfunc="nunique").add_suffix("_products")
    out = out.join(n).reset_index()
    last = k["date"].max()
    out["partial"] = (out["month"] == last.to_period("M").to_timestamp()) & (last.day < 28)
    return _round(out)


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
    # A card-month with fewer than MIN_DAYS priced days is left out before the median (audit 11), so a
    # card priced for a few days can't move a month. A month with no full card-month at all (the
    # month in progress) keeps every card and is marked partial.
    full_months = set(cur.loc[cur["days"] >= MIN_DAYS, "month"])
    agg = cur[(cur["days"] >= MIN_DAYS) | ~cur["month"].isin(full_months)]
    by_vendor = agg.groupby(["month", "vendor"])["premium_pct"].median().unstack()
    series = by_vendor.reset_index().rename(columns={"NVIDIA": "nvidia_pct", "AMD": "amd_pct"})
    series["all_pct"] = series["month"].map(agg.groupby("month")["premium_pct"].median())
    series["cards"] = series["month"].map(agg.groupby("month").size())
    per_vendor = agg.groupby(["month", "vendor"]).size().unstack()
    for v in ("NVIDIA", "AMD"):
        series[f"{v.lower()}_cards"] = series["month"].map(per_vendor[v]) if v in per_vendor else 0
    series["partial"] = ~series["month"].isin(full_months)
    # Which cards are in the basket each month, so a swap of one card for another is seen even when
    # the count stays the same. A card belongs from its first to its last month with MIN_DAYS priced
    # days: a short stock-out in between doesn't take it out of the basket (it only drops out of that
    # month's median), so one thin month can't reset "the same cards" (review of audit 11).
    lab = cur.assign(card=cur["gpu_model"] + " " + cur["variant"].astype(str))
    span = lab[lab["days"] >= MIN_DAYS].groupby("card")["month"].agg(["min", "max"])
    members = pd.Series({m: frozenset(span.index[(span["min"] <= m) & (span["max"] >= m)]) for m in sorted(full_months)}, dtype=object)
    series = _round(series[series["month"] >= "2025-03-01"])
    series.attrs["members"] = {pd.Timestamp(k): v for k, v in members.items()}
    # Launch context: each card's premium over its first LAUNCH_MONTHS full months on sale, and its age now.
    full = cur[cur["days"] >= MIN_DAYS].sort_values("month")
    first = full.groupby(["gpu_model", "variant"])["month"].min().rename("first_month")
    early = full.merge(first.reset_index(), on=["gpu_model", "variant"])
    early = early[early["month"] < early["first_month"] + pd.DateOffset(months=LAUNCH_MONTHS)]
    series.attrs["launch"] = {
        "premium": early.groupby(["gpu_model", "variant"])["premium_pct"].mean(),
        "vendor": early.groupby(["gpu_model", "variant"])["vendor"].first(),
        "first_month": first,
    }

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
    pairs = []
    for model, g in t.groupby("gpu_model"):
        if len(g) == 2:
            hi, lo = g.sort_values("gb").iloc[1], g.sort_values("gb").iloc[0]
            pairs.append({"gpu_model": model, "extra_gb": float(hi.gb - lo.gb),
                          "extra_rise_usd": round(float(hi.change_usd - lo.change_usd), 0),
                          "usd_per_extra_gb": round(float((hi.change_usd - lo.change_usd) / (hi.gb - lo.gb)), 1)})
    out["same_chip_pairs"] = pairs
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
    return out


def headline(dram: pd.DataFrame, gpu: pd.DataFrame, ctrl: pd.DataFrame | None = None) -> dict:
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
        for v in ("nvidia", "amd"):
            if f"{v}_cards" in last and pd.notna(last[f"{v}_cards"]):
                h[f"{v}_cards"] = int(last[f"{v}_cards"])
        members = gpu.attrs.get("members") or {}
        same = lambda a, b: (members.get(pd.Timestamp(a)) == members.get(pd.Timestamp(b))) if members else None
        since = g[g["month"] >= BASE_MONTHS[0]]
        if members:
            h["cards_constant"] = bool(len(since) and all(same(m, last["month"]) for m in since["month"]))
        else:
            h["cards_constant"] = bool(len(since) and since["cards"].nunique() == 1)
        h["cards"] = int(since["cards"].iloc[-1]) if len(since) else None
        # The first month of the unbroken run, ending now, in which the basket held exactly today's cards.
        # Matched on the cards themselves, not their count, so replacing one card breaks the run.
        run_start = None
        for m in reversed(list(g["month"])):
            ok = same(m, last["month"]) if members else int(g.loc[g["month"] == m, "cards"].iloc[0]) == int(last["cards"])
            if not ok:
                break
            run_start = m
        if run_start is not None:
            h["basket_full_from"] = pd.Timestamp(run_start).strftime("%Y-%m")
        # Months before that run had a different set of cards: say when, so early figures aren't read as the same basket.
        changed = g[g["month"] < run_start] if run_start is not None else g.iloc[0:0]
        if len(changed):
            h["basket_changed_from"], h["basket_changed_to"] = (pd.Timestamp(changed["month"].min()).strftime("%Y-%m"),
                                                                pd.Timestamp(changed["month"].max()).strftime("%Y-%m"))
        # Launch premium and the trough: new cards usually launch above MSRP, so the late-2025 base is a low point.
        launch = gpu.attrs.get("launch")
        if launch is not None and len(launch["premium"]):
            h["launch_pct"] = round(float(launch["premium"].median()), 0)
            h["launch_cards"] = int(len(launch["premium"]))
            for v in ("NVIDIA", "AMD"):
                lv = launch["premium"][launch["vendor"] == v]
                if len(lv):
                    h[f"launch_{v.lower()}_pct"] = round(float(lv.median()), 0)
            fm = launch["first_month"]
            h["launch_from"], h["launch_to"] = (pd.Timestamp(fm.min()).strftime("%Y-%m"), pd.Timestamp(fm.max()).strftime("%Y-%m"))
            age = ((pd.Timestamp(last["month"]).to_period("M") - fm.dt.to_period("M")).apply(lambda d: d.n))
            h["card_age_months"] = int(round(float(age.median())))
            h["card_age_min"], h["card_age_max"] = int(age.min()), int(age.max())
        if h.get("basket_full_from"):
            win = g[g["month"] >= h["basket_full_from"]]
            tr = win.sort_values("all_pct").iloc[0]
            h.update(trough_pct=round(float(tr["all_pct"]), 0), trough_month=pd.Timestamp(tr["month"]).strftime("%Y-%m"))
        # The two vendors' paths: the recent month where they differed most (the page must not say "alike" blindly).
        recent = g.tail(6).dropna(subset=["nvidia_pct", "amd_pct"])
        if len(recent):
            gap = recent.assign(gap=(recent["nvidia_pct"] - recent["amd_pct"]).abs()).sort_values("gap").iloc[-1]
            h.update(vendor_gap_month=pd.Timestamp(gap["month"]).strftime("%Y-%m"), vendor_gap_nvidia_pct=round(float(gap["nvidia_pct"]), 0),
                     vendor_gap_amd_pct=round(float(gap["amd_pct"]), 0), vendor_gap_pp=round(float(gap["gap"]), 0))
    if ctrl is not None and not ctrl.empty:
        c = ctrl[~ctrl["partial"]]
        for col, key in (("memory_index", "kit"), ("cpu_index", "cpu")):
            if col in c.columns and c[col].notna().any():
                r = c.dropna(subset=[col]).iloc[-1]
                h.update({f"{key}_index_latest": round(float(r[col]), 0), f"{key}_index_month": pd.Timestamp(r["month"]).strftime("%Y-%m")})
                since = c[(c["month"] >= "2025-09-01")].dropna(subset=[col])
                if len(since):
                    pk = since.sort_values(col).iloc[-1]
                    h.update({f"{key}_index_peak": round(float(pk[col]), 0), f"{key}_index_peak_month": pd.Timestamp(pk["month"]).strftime("%Y-%m")})
    return h


def build(asp, seg_raw, controls, prices) -> dict:
    dram = dram_price_index(asp)
    series, ai, cards = gpu_premium(prices)
    ctrl = control_index(controls)
    statements = pd.DataFrame()
    if asp is not None and not asp.empty:
        statements = asp[asp["basis"].isin(["qoq", "fy"])].sort_values(["fiscal_year", "fiscal_quarter"], ascending=False)
        statements = statements[statements["fiscal_year"] >= 2025][
            ["fiscal_year", "fiscal_quarter", "basis", "asp_phrase", "asp_low", "asp_high", "sentence", "form", "filed", "url"]]
        statements = statements.assign(label=[fq_label(r.fiscal_year, r.fiscal_quarter) if r.fiscal_quarter else f"Fiscal {r.fiscal_year}"
                                              for r in statements.itertuples()])
    return {
        "headline": headline(dram, series, ctrl),
        "dram_index": dram,
        "dram_revenue": dram_revenue(seg_raw),
        "retail_controls": ctrl,
        "gpu_premium": series,
        "ai_channel": ai,
        "cards": cards.drop(columns=["gpu_model"], errors="ignore"),
        "card_window": {"base": list(BASE_MONTHS), "late": cards.attrs.get("late_months", [])},
        "card_fit": card_fit(cards) if len(cards) else {},
        "micron_statements": statements,
        "notes": [
            "DRAM index: Micron's stated DRAM average-selling-price changes, chained; Jun-Aug 2025 = 100. Band = Micron's own ranges.",
            "Micron's ASP mixes HBM and conventional DRAM, so it tracks the price Micron gets, not a spot or contract quote.",
            "GPU premium: each RTX 50 / RX 9000 card's cheapest Amazon.com listing per day vs launch MSRP, monthly median, then median across cards. RTX 5090 shown separately.",
            "Retail controls: desktop DDR5/DDR4 kits and desktop CPUs at the same retailer, each product indexed to Sep 2025 = 100, median per group. CPUs carry no graphics memory.",
            "Supply-cut reports for GeForce are unconfirmed by NVIDIA and are shown only as reports.",
        ],
    }
