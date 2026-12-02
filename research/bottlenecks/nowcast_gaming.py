import sys; sys.path.insert(0,'.'); from common import *; import drivers
md=drivers.monthly_drivers()
aib=(md["TW MSI"].v+md["TW ASUS"].v+md["TW Gigabyte"].v).to_frame("v")
for tname,tdf in {"NVDA gaming":seg("NVDA","Gaming"),"AMD total":company("AMD"),"NVDA total":company("NVDA")}.items():
  df=tdf.copy().reset_index(drop=True); q=df.calendar_quarter.dt.quarter
  df["y"]=np.log(df.revenue).diff()
  for name,src in [("MSI",md["TW MSI"]),("AIB basket",aib),("ETH miner $/hash lead3",md["crypto ETH miner $ per hash"])]:
    L=3 if "lead3" in name else 0
    xs=pd.Series([monthly_over_period(src,"v",a,b,L) for a,b in zip(df.period_start,df.period_end)]); df["x"]=np.log(xs).diff()
    e_m,e_b,pairs=[],[],[]
    for i in range(len(df)):
      tr=df.iloc[:i].dropna(subset=["x","y"]); row=df.iloc[i]
      if len(tr)<10 or np.isnan(row.x) or np.isnan(row.y): continue
      # seasonal dummies + x
      def X(d): return np.column_stack([pd.get_dummies(d.calendar_quarter.dt.quarter).reindex(columns=[1,2,3,4],fill_value=0).values.astype(float), d.x.values])
      b=np.linalg.lstsq(X(tr),tr.y.values,rcond=None)[0]
      pred=X(row.to_frame().T.astype({"x":float}).assign(calendar_quarter=pd.to_datetime([row.calendar_quarter])))@b
      base=tr[tr.calendar_quarter.dt.quarter==row.calendar_quarter.quarter].y.mean()
      e_m.append(abs(pred[0]-row.y)); e_b.append(abs(base-row.y)); pairs.append((row.calendar_quarter.date(),regime(row.calendar_quarter)))
    if e_m:
      e_m,e_b=np.array(e_m),np.array(e_b); wins=(e_m<e_b).mean()
      ai=[p[1]=="AI build-out" for p in pairs]; pan=[p[1]=="pandemic supply cap" for p in pairs]
      f=lambda a,m: a[np.array(m)].mean()*100 if any(m) else np.nan
      print(f"{tname:12s} {name:24s} n={len(e_m)} {pairs[0][0]}..{pairs[-1][0]}  MAE model {e_m.mean()*100:.1f}pp vs seasonal-naive {e_b.mean()*100:.1f}pp  model wins {wins:.0%} | pandemic {f(e_m,pan):.1f} vs {f(e_b,pan):.1f} | AI {f(e_m,ai):.1f} vs {f(e_b,ai):.1f}")
