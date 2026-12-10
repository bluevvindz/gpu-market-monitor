"""Temporary probe: fetch GCAT (CC-BY) raw tables and CelesTrak aggregates. Branch-only; delete before any merge."""
import csv, gzip, io, json, os, sys, urllib.request, collections
UA = {"User-Agent": "secondorderdata-probe/0.1"}
def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()
out = "probe/out"; os.makedirs(out, exist_ok=True)
status = {}
for name, url in [
    ("launchlog", "https://planet4589.org/space/gcat/tsv/derived/launchlog.tsv"),
    ("orgs", "https://planet4589.org/space/gcat/tsv/tables/orgs.tsv"),
    ("lv", "https://planet4589.org/space/gcat/tsv/tables/lv.tsv"),
    ("satcat", "https://planet4589.org/space/gcat/tsv/cat/satcat.tsv"),
]:
    try:
        b = get(url)
        with gzip.open(f"{out}/{name}.tsv.gz", "wb") as f: f.write(b)
        status[name] = len(b)
        print(name, len(b), b[:600].decode("utf-8", "replace").splitlines()[:3])
    except Exception as e:
        status[name] = f"ERR {e}"; print(name, "ERR", e)
# CelesTrak: aggregates only (no raw redistribution)
try:
    b = get("https://celestrak.org/pub/satcat.csv")
    rows = list(csv.DictReader(io.StringIO(b.decode("utf-8", "replace"))))
    print("celestrak satcat cols", list(rows[0].keys()))
    active = [r for r in rows if r.get("OPS_STATUS_CODE") in ("+", "P", "B", "S", "X")]
    by_owner = collections.Counter(r["OWNER"] for r in active)
    starlink = sum(1 for r in active if r["OBJECT_NAME"].startswith("STARLINK"))
    onorbit = [r for r in rows if not r.get("DECAY_DATE")]
    by_type = collections.Counter(r["OBJECT_TYPE"] for r in onorbit)
    # active payloads by launch year
    yr = collections.Counter(r["LAUNCH_DATE"][:4] for r in active)
    agg = {"rows": len(rows), "active": len(active), "starlink_active": starlink,
           "active_by_owner_top": by_owner.most_common(25), "onorbit_by_type": by_type,
           "active_by_launch_year": sorted(yr.items())}
    json.dump(agg, open(f"{out}/celestrak_agg.json", "w"), indent=1, default=dict)
    status["celestrak_satcat"] = len(rows)
except Exception as e:
    status["celestrak_satcat"] = f"ERR {e}"; print("celestrak ERR", e)
for grp in ["active", "starlink", "stations", "gps-ops"]:
    try:
        b = get(f"https://celestrak.org/NORAD/elements/gp.php?GROUP={grp}&FORMAT=json")
        status[f"gp_{grp}"] = len(json.loads(b))
    except Exception as e:
        status[f"gp_{grp}"] = f"ERR {e}"
print(json.dumps(status, indent=1))
json.dump(status, open(f"{out}/status.json", "w"), indent=1)
# second pass: sites table + small GP sample for the mockup globe
try:
    b = get("https://planet4589.org/space/gcat/tsv/tables/sites.tsv")
    with gzip.open(f"{out}/sites.tsv.gz", "wb") as f: f.write(b)
except Exception as e: print("sites ERR", e)
try:
    gp = json.loads(get("https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=json"))
    keep = [g for g in gp if not g["OBJECT_NAME"].startswith(("STARLINK","ONEWEB"))]
    sl = [g for g in gp if g["OBJECT_NAME"].startswith("STARLINK")][::8]
    ow = [g for g in gp if g["OBJECT_NAME"].startswith("ONEWEB")][::3]
    sample = keep + sl + ow
    with gzip.open(f"{out}/gp_sample.json.gz", "wt") as f: json.dump(sample, f)
    print("gp sample", len(sample), len(gp))
except Exception as e: print("gp ERR", e)
