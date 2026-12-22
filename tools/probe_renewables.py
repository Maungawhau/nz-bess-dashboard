"""Probe for the renewables page: fleet columns, unit coverage, offer forecasts, hydro storage sources."""
import sys, os, xml.etree.ElementTree as ET
from datetime import date
import pandas as pd
sys.path.insert(0, ".")
from pipeline import emi, bess as B
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 60); pd.set_option("display.max_colwidth", 40)

def prefixes(p):
    r = emi._get(f"{emi.BLOB}?restype=container&comp=list&prefix={p}&delimiter=/&maxresults=5000")
    root = ET.fromstring(r.content)
    return [x.findtext("Name") for x in root.iter("BlobPrefix")], [x.findtext("Name") for x in root.iter("Blob")][:15]

for p in ["Datasets/", "Datasets/Wholesale/", "Datasets/Wholesale/Generation/", "Datasets/Wholesale/Generation/GenerationFleet/",
          "Datasets/Wholesale/Hydrological/", "Datasets/Environment/", "Datasets/Wholesale/Hydrology/"]:
    try:
        print("\n##", p, prefixes(p))
    except Exception as e:
        print("##", p, "ERR", e)

n = emi.list_blobs("Datasets/Environment/HydrologicalModellingDataset/")
print("\n## HMD folders", sorted({x.split("/")[3] for x in n if x.count("/") >= 4}))
print("\n".join([x for x in n if "Flows_" not in x]))
for x in [x for x in n if "torage" in x and x.lower().endswith(".csv")][:8]:
    t = emi.read_csv(x); print("\n###", x, len(t), list(t.columns)); print(t.tail(3).to_string()[:1500])
ex = [x for x in emi.list_blobs("Datasets/Wholesale/Generation/GenerationFleet/Existing/") if x.lower().endswith(".csv")]
f = sorted(ex)[-1]; print("\n## fleet file", f)
fl = emi.read_csv(f)
print(list(fl.columns)); print(len(fl))
for c in fl.columns:
    if fl[c].nunique() < 30:
        print(c, fl[c].value_counts().to_dict())
txt = fl["TechnologyCode"].astype(str).str.upper()
print(fl.to_string())
for k in []:
    print(f"\n-- {k}"); print(fl[txt.str.contains(k)].head(40).to_string())

d = date(2026, 12, 10)
co = B.cleared_long(d)
e = co[co.kind == "energy"].groupby(["poc", "unit"])["mw"].sum().reset_index()
print("\n## cleared units", len(e))
ucol = [c for c in fl.columns if "unit" in c.lower()]
pcol = [c for c in fl.columns if "point" in c.lower() or "poc" in c.lower()]
print("unit/poc cols", ucol, pcol)
if ucol and pcol:
    m = e.merge(fl, left_on=["poc", "unit"], right_on=[pcol[0], ucol[0]], how="left", indicator=True)
    print(m["_merge"].value_counts())
    print("unmatched:", m[m._merge == "left_only"][["poc", "unit", "mw"]].to_string())
    print(m.drop(columns=["_merge"]).to_string()[:12000])

# offers forecast for wind/solar
path = emi.find_file("offers", d); emi.read_csv(path, nrows=1)
local = os.path.join(emi.CACHE_DIR, path)
hdr = pd.read_csv(local, nrows=5); print("\n## offers cols", list(hdr.columns)); print(hdr.to_string())
parts = []
for ch in pd.read_csv(local, chunksize=500_000, low_memory=False):
    ch = ch[ch["ProductType"].astype(str).str.upper().str.startswith("ENERGY") & ch["IsLatestYesNo"].astype(str).str.upper().str.startswith("Y")]
    parts.append(ch[ch["ForecastOfGenerationPotentialMegawatts"].notna()])
o = pd.concat(parts)
print("rows with forecast", len(o))
g = o.groupby(["PointOfConnectionCode", "UnitCode"]).agg(n=("ForecastOfGenerationPotentialMegawatts", "size"),
     fmax=("ForecastOfGenerationPotentialMegawatts", "max"), mx=("MaximumOutputMegawatts", "max"))
print(g.to_string())
print(o.head(10).to_string())

for k, pre in [("genmd", "Datasets/Wholesale/Generation/Generation_MD/")]:
    n = emi.list_blobs(pre); print("\n##", k, len(n), n[-3:])
    if n:
        x = emi.read_csv(n[-1], nrows=5); print(list(x.columns)); print(x.to_string())
