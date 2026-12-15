"""Estimated constrained-on compensation for batteries (Code clauses 13.202-13.204).

A participant is "constrained on" when it is dispatched at an offer (or bid) price that is out of merit
against the FINAL price for the trading period. Under real-time pricing the final price is the time-weighted
average of the 5-minute dispatch prices, so a battery dispatched in a high-priced interval can be out of
merit against a lower half-hour average. Situations that apply to a battery:

  13.202(a) energy:   discharge dispatched from an offer tranche priced ABOVE the final price at its node
  13.202(c) reserve:  FIR/SIR dispatched from a reserve offer tranche priced ABOVE the final reserve price
  13.202(d) charging: load dispatched under a bid tranche priced BELOW the final price at its node

Amount per tranche = dispatched MW x |offer or bid price - final price| x duration (13.204), using the
LAST offer/bid for the trading period (EMI IsLatestYesNo = Y). Dispatched MW is allocated to tranches in
merit order: cheapest offers first, highest bids first.

This is an ESTIMATE rebuilt from public data. The clearing manager's figure can differ because:
  - it caps the quantity using metered (reconciliation) volumes, which are not public daily (13.204(1));
  - reserve offers are split into PLSR/TWDR/IL classes but cleared reserve is published per unit only,
    so cleared reserve is allocated across all of the unit's reserve tranches;
  - exclusions for frequency keeping (13.212A) and ramping down (13.212B) are not modelled.
"""
from __future__ import annotations

import os
from datetime import date

import numpy as np
import pandas as pd

from . import emi

emi.DATASETS.setdefault("bids", ("BidsAndOffers/Bids", "_Bids.csv"))


def _units(registry):
    gen = {(b["poc"].upper(), str(b["gen_unit"]).upper()): b["id"] for b in registry if b.get("poc") and b.get("gen_unit")}
    load = {(b["poc"].upper(), str(b["load_unit"]).upper()): b["id"] for b in registry if b.get("poc") and b.get("load_unit")}
    return gen, load


def _read_filtered(key: str, d: date, pocs: set, wanted: list[str]) -> pd.DataFrame | None:
    """Read a (possibly very large) EMI file in chunks, keeping only rows at battery connection points."""
    path = emi.find_file(key, d)
    if path is None:
        return None
    emi.read_csv(path, nrows=1)                      # makes sure the file is in the local cache
    local = os.path.join(emi.LOCAL_DIR or emi.CACHE_DIR, path)
    parts = []
    for ch in pd.read_csv(local, chunksize=400_000, low_memory=False, usecols=emi.usecols_for(wanted)):
        ch = emi.resolve(ch, wanted)
        parts.append(ch[ch["poc"].astype(str).str.upper().isin(pocs)])
    df = pd.concat(parts, ignore_index=True)
    for c in ("mw", "price", "tp"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("poc", "unit", "product", "flow", "reserve_type", "is_latest"):
        if c in df:
            df[c] = df[c].fillna("").astype(str).str.strip().str.upper()
    if "is_latest" in df:
        df = df[df["is_latest"].str.startswith("Y")]
    return df


def _alloc_cost(qty: float, tranches: np.ndarray, ref: float, kind: str) -> tuple[float, float]:
    """Allocate qty MW to tranches [[mw, price], ...] in merit order.
    Returns ($/h of out-of-merit cost, MW that was out of merit)."""
    if qty <= 1e-6 or tranches.size == 0 or not np.isfinite(ref):
        return 0.0, 0.0
    order = np.argsort(tranches[:, 1]) if kind == "offer" else np.argsort(-tranches[:, 1])
    left, cost, oom = qty, 0.0, 0.0
    for mw, price in tranches[order]:
        if left <= 1e-9:
            break
        take = min(mw, left)
        left -= take
        gap = (price - ref) if kind == "offer" else (ref - price)
        if gap > 0:
            cost += take * gap
            oom += take
    return cost, oom


def compute_day(d: date, registry: list[dict], ep: pd.DataFrame, rp: pd.DataFrame | None) -> tuple[pd.DataFrame, list[str]]:
    """Per battery per TP: con_energy, con_reserve, con_charge ($), plus out-of-merit MWh."""
    warn: list[str] = []
    gen, load = _units(registry)
    pocs = {p for p, _ in gen} | {p for p, _ in load}
    if not pocs or ep is None:
        return pd.DataFrame(), warn

    # ---- interval-level dispatch ----
    co = emi.load("cleared_offers", d, ["date", "tp", "interval", "poc", "unit", "island", "mw_energy", "mw_fir", "mw_sir"])
    nv = emi.load("nodal_volumes", d, ["date", "tp", "interval", "poc", "unit", "load_mw"])
    if co is None:
        return pd.DataFrame(), [f"{d}: constrained-on skipped - no cleared offers"]
    for df in (co, nv):
        if df is not None and ("tp" not in df or df["tp"].isna().all()):
            df["tp"] = emi.interval_to_tp(df["interval"], d)
    n_int = co.groupby("tp")["interval"].nunique()          # dispatch intervals per TP (market-wide)
    co = co[[(p.upper(), u.upper()) in gen or (p.upper(), u.upper()) in load for p, u in zip(co["poc"], co["unit"])]].fillna(
        {"mw_energy": 0, "mw_fir": 0, "mw_sir": 0})
    if nv is not None:
        nv = nv[[(p.upper(), u.upper()) in load for p, u in zip(nv["poc"], nv["unit"])]]

    # ---- last offers and bids for the trading period ----
    off = _read_filtered("offers", d, pocs, ["tp", "poc", "unit", "product", "flow", "reserve_type", "is_latest", "tranche", "mw", "price"])
    bids = _read_filtered("bids", d, pocs, ["tp", "poc", "unit", "is_latest", "tranche", "mw", "price"])
    if off is None:
        warn.append(f"{d}: constrained-on skipped - offers file not published")
        return pd.DataFrame(), warn
    off = off[off["mw"] > 0]
    tr = {}
    for (tp, poc, unit, prod, rtype), g in off.groupby(["tp", "poc", "unit", "product", "reserve_type"]):
        k = "energy" if prod.startswith("EN") else ("fir" if "FIR" in rtype else "sir")
        tr[(int(tp), poc, unit, k)] = np.vstack([tr.get((int(tp), poc, unit, k), np.empty((0, 2))), g[["mw", "price"]].to_numpy(float)])
    if bids is not None:
        for (tp, poc, unit), g in bids[bids["mw"] > 0].groupby(["tp", "poc", "unit"]):
            tr[(int(tp), poc, unit, "bid")] = g[["mw", "price"]].to_numpy(float)
    elif load:
        warn.append(f"{d}: bids file not published - charging constrained-on not estimated")

    price = ep.assign(poc=ep["poc"].str.upper()).set_index(["tp", "poc"])["price"]
    rprice = {}
    if rp is not None:
        for _, r in rp.iterrows():
            rprice[(int(r["tp"]), str(r["island"]).upper()[:2], "fir")] = r.get("fir_price", np.nan)
            rprice[(int(r["tp"]), str(r["island"]).upper()[:2], "sir")] = r.get("sir_price", np.nan)
    isl = {b["id"]: b.get("island", "NI") for b in registry}

    acc: dict = {}
    def add(bess, tp, field, v):
        a = acc.setdefault((bess, int(tp)), {"con_energy": 0.0, "con_reserve": 0.0, "con_charge": 0.0, "oom_mwh": 0.0})
        a[field] += v

    for r in co.itertuples(index=False):
        tp, poc, unit = int(r.tp), r.poc.upper(), r.unit.upper()
        h = 0.5 / max(int(n_int.get(tp, 6)), 1)            # hours represented by this dispatch interval
        bess = gen.get((poc, unit)) or load.get((poc, unit))
        fp = price.get((tp, poc), np.nan)
        if (poc, unit) in gen and r.mw_energy > 0:
            c, oom = _alloc_cost(float(r.mw_energy), tr.get((tp, poc, unit, "energy"), np.empty((0, 2))), fp, "offer")
            add(bess, tp, "con_energy", c * h); add(bess, tp, "oom_mwh", oom * h)
        for k, q in (("fir", r.mw_fir), ("sir", r.mw_sir)):
            if q > 0:
                c, _ = _alloc_cost(float(q), tr.get((tp, poc, unit, k), np.empty((0, 2))), rprice.get((tp, isl[bess], k), np.nan), "offer")
                add(bess, tp, "con_reserve", c * h)
    if nv is not None:
        for r in nv.itertuples(index=False):
            if not (r.load_mw > 0):
                continue
            tp, poc, unit = int(r.tp), r.poc.upper(), r.unit.upper()
            h = 0.5 / max(int(n_int.get(tp, 6)), 1)
            c, _ = _alloc_cost(float(r.load_mw), tr.get((tp, poc, unit, "bid"), np.empty((0, 2))), price.get((tp, poc), np.nan), "bid")
            add(load[(poc, unit)], tp, "con_charge", c * h)

    if not acc:
        return pd.DataFrame(), warn
    out = pd.DataFrame([{"bess": b, "tp": tp, **v} for (b, tp), v in acc.items()])
    out["con_total"] = out[["con_energy", "con_reserve", "con_charge"]].sum(axis=1)
    out["date"] = d
    return out, warn
