"""Find HVDC flow / limit data in EMI and check the nodal-volumes route."""
import sys, xml.etree.ElementTree as ET
import pandas as pd
sys.path.insert(0, ".")
from pipeline import emi, bess as B
from datetime import date
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)

def prefixes(p):
    r = emi._get(f"{emi.BLOB}?restype=container&comp=list&prefix={p}&delimiter=/&maxresults=5000")
    root = ET.fromstring(r.content)
    return [x.findtext("Name") for x in root.iter("BlobPrefix")], [x.findtext("Name") for x in root.iter("Blob")]

seen = []
def walk(p, depth):
    ps, bs = prefixes(p)
    for x in ps:
        seen.append(x)
        if depth > 0 and not any(k in x for k in ("/20", "/19")):
            walk(x, depth - 1)
walk("Datasets/Wholesale/", 2)
print("\n".join(seen))
print("\n## HVDC-ish:", [x for x in seen if any(k in x.upper() for k in ("HVDC", "BRANCH", "FLOW", "TRANSMISSION", "CONSTRAINT", "LIMIT"))])
for p in [x for x in seen if any(k in x.upper() for k in ("HVDC", "BRANCH", "FLOW", "CONSTRAINT"))][:6]:
    n = [b for b in emi.list_blobs(p) if b.lower().endswith(".csv")]
    print("\n###", p, len(n), n[-2:])
    if n:
        t = emi.read_csv(n[-1], nrows=8); print(list(t.columns)); print(t.to_string()[:2500])
        full = emi.read_csv(n[-1])
        txt = full.astype(str).apply(lambda c: c.str.upper())
        m = txt.apply(lambda c: c.str.contains("HVDC|BEN_HAY|HAY_BEN|DC_|BEN2202|HAY2201", regex=True)).any(axis=1)
        print("hvdc rows", m.sum()); print(full[m].head(12).to_string()[:3000])
d = date(2026, 12, 10)
p = emi.find_file("nodal_volumes", d); print("\n## nodal", p)
t = emi.read_csv(p); print(list(t.columns)); print(t.head(4).to_string())
nv = B.nodal_volumes(d); co = B.cleared_long(d)
isl = co.groupby("poc")["island"].first()
print("pocs in nodal", nv.poc.nunique(), "with island from cleared", nv.poc.map(isl).notna().mean())
for c in t.columns:
    if "island" in c.lower(): print("island col", c, t[c].unique()[:5])
