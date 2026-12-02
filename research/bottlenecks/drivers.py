"""Lead/lag tests of candidate drivers vs NVDA/AMD revenue, by regime. qoq log changes (less trend-contaminated than yoy)."""
import sys, os; sys.path.insert(0, "."); from common import *

def monthly_drivers():
    m = {}
    t = pd.read_csv(f"{D}/tsmc_revenue_monthly.csv", parse_dates=["month"]).set_index("month")
    m["TSMC"] = t["revenue_ntd_m"]
    imp = pd.read_csv(f"{D}/us_imports_monthly.csv", parse_dates=["month"])
    imp = imp[imp.cty_code == "-"]
    for hs, lab in (("847150", "US server imports 847150"), ("8473301180", "US PCB-assembly imports 8473301180")):
        m[lab] = imp[imp.hs_code.astype(str) == hs].set_index("month").general_value_usd
    p = f"{D}/tw_monthly_revenue.csv"
    if os.path.exists(p):
        tw = pd.read_csv(p, parse_dates=["month"], dtype={"code": str})
        for c, g in tw.groupby("company"): m[f"TW {c}"] = g.set_index("month").revenue_ntd_k
    p = f"{D}/crypto_monthly.csv"
    if os.path.exists(p):
        cr = pd.read_csv(p, parse_dates=["month"]).set_index("month")
        for col in cr.columns: m[f"crypto {col}"] = cr[col]
        if {"eth_IssTotUSD", "eth_HashRate"} <= set(cr.columns):
            m["crypto ETH miner $ per hash"] = (cr.eth_IssTotUSD + cr.get("eth_FeeTotUSD", 0)) / cr.eth_HashRate
    return {k: v.sort_index().to_frame("v") for k, v in m.items()}

def quarterly_drivers():
    q = {}
    c = pd.read_csv(f"{D}/hyperscaler_capex_quarterly.csv", parse_dates=["calendar_quarter"])
    q["Hyperscaler capex (4 cos)"] = c[c.ticker == "TOTAL"].set_index("calendar_quarter").capex
    h = pd.read_csv(f"{D}/skhynix_q.csv", parse_dates=["quarter_end"])
    h["cq"] = h.quarter_end.dt.to_period("Q").dt.start_time
    q["SK hynix revenue"] = h.set_index("cq").revenue_krw_bn
    mu = company("MU"); q["Micron revenue"] = mu.set_index("calendar_quarter").revenue
    return q

def panel(target_df, monthly, quarterly, leads_m=(0, 3, 6), leads_q=(0, 1, 2)):
    df = target_df.copy().reset_index(drop=True)
    cols = []
    for name, s in monthly.items():
        for L in leads_m:
            col = f"{name} | lead {L}m"; df[col] = [monthly_over_period(s, "v", a, b, L) for a, b in zip(df.period_start, df.period_end)]; cols.append(col)
    for name, s in quarterly.items():
        s = s[~s.index.duplicated()].sort_index()
        for L in leads_q:
            col = f"{name} | lead {L}q"; df[col] = s.reindex(df.calendar_quarter - pd.DateOffset(months=3 * L)).values; cols.append(col)
    return df, cols

def run(targets, regimes_to_show=None, min_n=6):
    md, qd = monthly_drivers(), quarterly_drivers(); rows = []
    for tname, tdf in targets.items():
        df, cols = panel(tdf, md, qd); df["regime"] = df.calendar_quarter.map(regime)
        y = np.log(df.revenue.astype(float)).diff()
        for col in cols:
            x = np.log(df[col].astype(float).where(df[col] > 0)).diff()
            masks = [("ALL", df.regime.notna()), ("ex-pandemic", df.regime.notna() & (df.regime != "pandemic supply cap"))] + [(r, df.regime == r) for _, r in REGIMES]
            for reg, mask in masks:
                if regimes_to_show and reg not in regimes_to_show: continue
                n, r, lo, hi = corr_ci(x[mask], y[mask])
                if n >= min_n: rows.append(dict(target=tname, driver=col, regime=reg, n=n, r=r, lo=lo, hi=hi))
    return pd.DataFrame(rows)

if __name__ == "__main__":
    targets = {"NVDA total": company("NVDA"), "NVDA DC": seg("NVDA", "Data Center"), "NVDA gaming": seg("NVDA", "Gaming"), "AMD total": company("AMD")}
    out = run(targets)
    out.to_csv(f"{D}/out_drivers.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 2000)
    # robust = CI excludes 0 in ALL and ex-pandemic
    piv = out[out.regime.isin(["ALL", "ex-pandemic", "AI build-out", "pandemic supply cap", "pre-crypto", "crypto boom 1"])]
    piv = piv.assign(s=piv.apply(lambda r: f"{r.r:+.2f}{'*' if (r.lo>0 or r.hi<0) else ' '}(n{r.n})", axis=1))
    w = piv.pivot_table(index=["target", "driver"], columns="regime", values="s", aggfunc="first")
    print(w.to_string())
