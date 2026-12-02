import numpy as np, pandas as pd
D = "/tmp/claude-0/d"
REGIMES = [  # calendar-quarter start dates (inclusive), label
    ("2015-01-01", "pre-crypto"),
    ("2017-04-01", "crypto boom 1"),
    ("2018-07-01", "crypto bust / channel glut"),
    ("2019-07-01", "normal"),
    ("2020-04-01", "pandemic supply cap"),   # Kevin: 2020Q2-2022Q1 supply-bound
    ("2022-04-01", "glut + ETH merge"),
    ("2023-04-01", "AI build-out"),
]
def regime(q):
    q = pd.Timestamp(q); lab = None
    for start, l in REGIMES:
        if q >= pd.Timestamp(start): lab = l
    return lab

def seg(ticker, segment):
    s = pd.read_csv(f"{D}/segment_revenue_quarterly.csv", parse_dates=["period_start", "period_end", "calendar_quarter"])
    s = s[(s.ticker == ticker) & (s.segment == segment)].sort_values("calendar_quarter")
    return s.drop_duplicates("calendar_quarter", keep="last")[["calendar_quarter", "period_start", "period_end", "revenue"]]

def company(ticker):
    c = pd.read_csv(f"{D}/company_quarterly.csv", parse_dates=["period_start", "period_end", "calendar_quarter"])
    c = c[c.ticker == ticker].sort_values("calendar_quarter").drop_duplicates("calendar_quarter", keep="last")
    return c[["calendar_quarter", "period_start", "period_end", "revenue"]].dropna()

def period_months(ps, pe):
    ms = pd.date_range(pd.Timestamp(ps) - pd.DateOffset(months=1), pd.Timestamp(pe), freq="MS")
    return [m for m in ms if pd.Timestamp(ps) <= m + pd.Timedelta(days=14) <= pd.Timestamp(pe)]

def monthly_over_period(m, col, ps, pe, lead_months=0):
    """Sum a monthly series over the months whose 15th falls in [ps, pe], shifted earlier by lead_months."""
    months = [x - pd.DateOffset(months=lead_months) for x in period_months(ps, pe)]
    v = m[col].reindex(months)
    return v.sum() if len(months) == 3 and v.notna().all() else np.nan

def corr_ci(x, y, n_boot=2000, seed=0):
    x, y = np.asarray(x, float), np.asarray(y, float); ok = ~(np.isnan(x) | np.isnan(y)); x, y = x[ok], y[ok]
    if len(x) < 5: return len(x), np.nan, np.nan, np.nan
    r = np.corrcoef(x, y)[0, 1]; rng = np.random.default_rng(seed); bs = []
    for _ in range(n_boot):
        i = rng.integers(0, len(x), len(x))
        if np.std(x[i]) > 0 and np.std(y[i]) > 0: bs.append(np.corrcoef(x[i], y[i])[0, 1])
    return len(x), r, np.percentile(bs, 5), np.percentile(bs, 95)
