import sys; sys.path.insert(0, "."); from common import *
t = pd.read_csv(f"{D}/tsmc_revenue_monthly.csv", parse_dates=["month"]).set_index("month")
targets = {"NVDA total": company("NVDA"), "NVDA data center": seg("NVDA", "Data Center"),
           "NVDA gaming": seg("NVDA", "Gaming"), "AMD total": company("AMD")}
rows = []
for name, df in targets.items():
    df = df.copy()
    for L in (0, 3, 6):
        df[f"tsmc_L{L}"] = [monthly_over_period(t, "revenue_ntd_m", a, b, L) for a, b in zip(df.period_start, df.period_end)]
    df["regime"] = df.calendar_quarter.map(regime)
    for kind, k in (("qoq", 1), ("yoy", 4)):
        y = np.log(df.revenue).diff(k)
        for L in (0, 3, 6):
            x = np.log(df[f"tsmc_L{L}"]).diff(k)
            for reg, mask in [("ALL", df.regime.notna()), ("ALL ex-pandemic", df.regime != "pandemic supply cap")] + \
                             [(r, df.regime == r) for _, r in REGIMES]:
                n, r, lo, hi = corr_ci(x[mask], y[mask])
                if n >= 5: rows.append(dict(target=name, change=kind, tsmc_lead_m=L, regime=reg, n=n, r=round(r, 2), ci90=f"[{lo:+.2f},{hi:+.2f}]"))
out = pd.DataFrame(rows)
pd.set_option("display.width", 200); pd.set_option("display.max_rows", 500)
print(out.to_string(index=False))
out.to_csv("/tmp/claude-0/d/out_tsmc_regimes.csv", index=False)
