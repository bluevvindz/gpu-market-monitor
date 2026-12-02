import sys; sys.path.insert(0,'.'); from common import *; import drivers
def sa(s, q):  # remove calendar-quarter-of-year mean from qoq log changes
    return s - s.groupby(q.dt.quarter).transform("mean")
md=drivers.monthly_drivers()
keys=[k for k in md if k.startswith("TW ")]+["crypto ETH miner $ per hash","crypto eth_IssTotUSD","US server imports 847150"]
targets={"NVDA DC":seg("NVDA","Data Center"),"NVDA gaming":seg("NVDA","Gaming"),"NVDA total":company("NVDA"),"AMD total":company("AMD")}
rows=[]
for tn,tdf in targets.items():
  df=tdf.copy().reset_index(drop=True); df["reg"]=df.calendar_quarter.map(regime)
  y=sa(np.log(df.revenue).diff(), df.calendar_quarter)
  for k in keys:
    for L in (0,3):
      xs=pd.Series([monthly_over_period(md[k],"v",a,b,L) for a,b in zip(df.period_start,df.period_end)])
      x=sa(np.log(xs.where(xs>0)).diff(), df.calendar_quarter)
      for reg,m in [("ALL",df.reg.notna()),("ex-pandemic",df.reg.notna()&(df.reg!="pandemic supply cap")),("pre-AI ex-pand",df.reg.notna()&~df.reg.isin(["pandemic supply cap","AI build-out"])),("pandemic",df.reg=="pandemic supply cap"),("AI",df.reg=="AI build-out")]:
        n,r,lo,hi=corr_ci(x[m],y[m],n_boot=1000)
        rows.append(dict(t=tn,k=k.replace("TW ",""),L=L,reg=reg,n=n,r=r,lo=lo,hi=hi))
o=pd.DataFrame(rows); o.to_csv(f"{D}/out_tw_sa.csv",index=False)
o["s"]=o.apply(lambda r:f"{r.r:+.2f}{'*' if (r.lo>0 or r.hi<0) else ' '}{r.n:>3}",axis=1)
pd.set_option("display.width",250); pd.set_option("display.max_rows",500)
for tn in targets:
  w=o[o.t==tn].pivot_table(index=["k","L"],columns="reg",values="s",aggfunc="first")[["ALL","ex-pandemic","pre-AI ex-pand","pandemic","AI"]]
  print("=====",tn); print(w.to_string())
