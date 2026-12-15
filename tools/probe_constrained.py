"""Dry run of the constrained-on estimate for a few days (debug aid, no data written)."""
import sys, time
from datetime import date
import pandas as pd
sys.path.insert(0, ".")
from pipeline import emi, bess as B, constrained as C
from pipeline.build import load_config
settings, registry = load_config()
pd.set_option("display.width", 200)
days = [date.fromisoformat(x) for x in (sys.argv[1:] or ["2026-07-27", "2026-08-06", "2026-11-04", "2026-12-10"])]
for d in days:
    t0 = time.time()
    ep, rp = B.energy_prices(d), B.reserve_prices(d)
    co = B.cleared_long(d)
    rev, _ = B.compute_day(d, registry, settings, co)
    con, w = C.compute_day(d, registry, ep, rp)
    print(f"\n===== {d}  ({time.time()-t0:.0f}s)  warnings: {w}")
    if con.empty:
        print("no constrained-on"); emi.clear_cache(); continue
    s = con.groupby("bess")[["con_energy", "con_reserve", "con_charge", "con_total", "oom_mwh"]].sum().round(0)
    r = rev.groupby("bess")[["arbitrage_rev", "fir_rev", "sir_rev"]].sum().round(0)
    print(s.join(r, how="outer").fillna(0).to_string())
    top = con.sort_values("con_total", ascending=False).head(6)
    top = top.merge(rev[["bess", "tp", "price", "discharge_mw", "charge_mw", "fir_mw", "sir_mw"]], on=["bess", "tp"], how="left")
    print("top TPs:\n", top.round(1).to_string(index=False))
    emi.clear_cache()
