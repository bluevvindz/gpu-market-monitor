"""Temporary probe (branch only, delete before merge). Pass 3: GP sample for mockup."""
import gzip, json, os, urllib.request
UA = {"User-Agent": "secondorderdata-probe/0.1"}
def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()
out = "probe/out"; os.makedirs(out, exist_ok=True)
# third pass: GP sample from groups not yet fetched today (CelesTrak: once per update)
gp=[]
for url in ["https://celestrak.org/NORAD/elements/supplemental/sup-gp.php?FILE=starlink&FORMAT=json",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=oneweb&FORMAT=json",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=gnss&FORMAT=json",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=geo&FORMAT=json",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=visual&FORMAT=json",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=json"]:
    try:
        d=json.loads(get(url)); print(url[-40:], len(d))
        if "starlink" in url: d=d[::5]
        gp+=d
    except Exception as e: print(url, "ERR", e)
keys=["OBJECT_NAME","NORAD_CAT_ID","EPOCH","MEAN_MOTION","ECCENTRICITY","INCLINATION","RA_OF_ASC_NODE","ARG_OF_PERICENTER","MEAN_ANOMALY","BSTAR","MEAN_MOTION_DOT","MEAN_MOTION_DDOT"]
gp=[{k:g.get(k) for k in keys} for g in gp]
with gzip.open(f"{out}/gp_sample.json.gz","wt") as f: json.dump(gp,f)
print("gp sample", len(gp))
