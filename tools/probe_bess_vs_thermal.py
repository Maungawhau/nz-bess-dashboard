"""When flexible thermal ran, why weren't the batteries discharging more? Compares last energy offers per TP:
battery MW offered at/below the node's final price vs above it, and against the highest offer price thermal cleared at."""
import sys, os, glob, json
from datetime import date, timedelta
import numpy as np, pandas as pd, yaml
sys.path.insert(0, ".")
from pipeline import emi

COGEN = {"glenbrook-steel", "kinleith", "fonterra-dairy-whareroa", "kapuni"}
meta = json.load(open("docs/data/ren/meta.json"))
flex = {tuple(u.split("/")) for s in meta["stations"] if s["fuel"] in ("gas", "coal", "diesel") and s["id"] not in COGEN for u in s["units"]}
cfg = yaml.safe_load(open("config/bess.yaml"))
bunits = {(b["poc"], b["gen_unit"]): b["id"] for b in cfg["bess"]}
tp = pd.concat([pd.read_csv(f) for f in glob.glob("data/processed/tp/*.csv.gz")]); tp["date"] = tp.date.astype(str)
ren = []
a, b_ = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
out = []
d = a
while d <= b_:
    ds = str(d)
    rf = glob.glob(f"data/processed/ren/{ds[:7]}/{ds}.csv.gz")
    path = emi.find_file("offers", d)
    if not rf or path is None:
        d += timedelta(days=1); continue
    r = pd.read_csv(rf[0]); r = r[r.tp > 0]
    emi.read_csv(path, nrows=1); local = os.path.join(emi.LOCAL_DIR or emi.CACHE_DIR, path)
    want = ["tp", "poc", "unit", "product", "is_latest", "tranche", "mw", "price"]
    parts = []
    for ch in pd.read_csv(local, chunksize=500_000, low_memory=False, usecols=emi.usecols_for(want)):
        ch = emi.resolve(ch, want)
        for c in ("poc", "unit", "product", "is_latest"):
            ch[c] = ch[c].astype(str).str.strip().str.upper()
        ch = ch[ch["product"].str.startswith("ENERGY") & ch["is_latest"].str.startswith("Y")]
        key = list(zip(ch.poc, ch.unit))
        ch = ch[np.array([(k in flex) or (k in bunits) for k in key], dtype=bool)]
        parts.append(ch)
    o = pd.concat(parts); o["tp"] = pd.to_numeric(o.tp); o["mw"] = pd.to_numeric(o.mw); o["price"] = pd.to_numeric(o.price)
    o = o.sort_values(["tp", "poc", "unit", "price"])
    # thermal cleared MW per unit/TP from ren data is per station; use unit offers + station cleared share approx: walk each unit's stack to its cleared MW
    st_of = {tuple(u.split("/")): s["id"] for s in meta["stations"] for u in s["units"]}
    clr = r.set_index(["tp", "station"])["mw"].to_dict()
    for t, g in o.groupby("tp"):
        th = g[[(p, u) in flex for p, u in zip(g.poc, g.unit)]]
        thermal_mw, thermal_px = 0.0, np.nan
        for (p, u), gu in th.groupby(["poc", "unit"]):
            c = clr.get((t, st_of.get((p, u))), 0.0)
            if c <= 1: continue
            thermal_mw += c
            cum = gu.mw.cumsum().values; px = gu.price.values
            i = min(np.searchsorted(cum, c - 1e-6), len(px) - 1)
            thermal_px = np.nanmax([thermal_px, px[i]])
        bt = tp[(tp.date == ds) & (tp.tp == t)].set_index("bess")
        for (p, u), gu in g[[(p, u) in bunits for p, u in zip(g.poc, g.unit)]].groupby(["poc", "unit"]):
            bid = bunits[(p, u)]
            if bid not in bt.index: continue
            row = bt.loc[bid]
            fp, dis = row["price"], row["discharge_mw"]
            res = max(row["fir_mw"], row["sir_mw"])
            out.append(dict(date=ds, tp=t, bess=bid, thermal_mw=thermal_mw, thermal_px=thermal_px, final=fp, dis=dis, res=res,
                            offered=gu.mw.sum(), cheap=gu[gu.price <= fp].mw.sum(),
                            above_thermal=gu[gu.price > (thermal_px if np.isfinite(thermal_px) else 1e9)].mw.sum(),
                            min_unused_px=gu[gu.price > fp].price.min()))
    emi.clear_cache()
    print(ds, "ok", flush=True)
    d += timedelta(days=1)
df = pd.DataFrame(out)
df.to_csv("bess_vs_thermal.csv", index=False)
on = df[df.thermal_mw > 20]
pmax = {b["id"]: b["power_mw"] for b in cfg["bess"]}
on = on.assign(pmax=on.bess.map(pmax))
on["unused"] = (on.pmax - on.dis).clip(lower=0)
on["not_offered"] = (on.pmax - on.offered).clip(lower=0)
on["cheap_not_dispatched"] = (on.cheap - on.dis).clip(lower=0)
on["priced_above_final"] = (on.offered - on.cheap).clip(lower=0)
print("\n## thermal-on battery half-hours:", len(on))
print(on.groupby("bess")[["pmax", "dis", "res", "offered", "not_offered", "cheap_not_dispatched", "priced_above_final", "above_thermal", "thermal_px", "final", "min_unused_px"]].mean().round(1).to_string())
print("\n## all battery half-hours, same columns")
df = df.assign(pmax=df.bess.map(pmax))
print(df.groupby("bess")[["pmax", "dis", "offered", "cheap", "final", "min_unused_px"]].mean().round(1).to_string())
print("\n## share of thermal-on hh where battery's cheapest unused tranche was priced above thermal's marginal offer")
on["above"] = on.min_unused_px > on.thermal_px
print(on.groupby("bess")["above"].mean().round(2).to_string())
print("\n## by month")
on["mon"] = on.date.str[:7]
print(on.groupby("mon")[["dis", "offered", "priced_above_final", "thermal_px", "final", "min_unused_px", "above"]].mean().round(1).to_string())
