"""What did the batteries push out of (and pull into) the energy stack? An offer-stack counterfactual.

For every trading period, using the last energy offer of every generating unit and the cleared MW:
  discharge:  take the batteries' discharge MW out and fill it from the cheapest offer tranches that were NOT
              dispatched (wind and solar capped at their offered forecast). Those tranches are what the batteries
              displaced, by fuel.
  charging:   take the batteries' charging load out and back off the most expensive tranches that WERE
              dispatched. Those tranches ran to supply the charging, by fuel.
Three versions: "hv" lets South Island offers in only up to the HVDC headroom in that half-hour (the main
estimate); "ni" uses North Island offers only and "nz" the whole national stack (the two bounds).

Only offers priced at/above the node's final price can replace discharge, and only dispatched offers priced
at/below it can be backed off for charging (cheaper offers that didn't run were physically held back; dearer
ones that ran were constrained on). It otherwise ignores transmission constraints and losses, unit commitment (a slow plant that was off can't start for one
half-hour), reserve co-optimisation, and the fact that hydro water not used now is used later. It is a
short-run "next offer in the stack" estimate, not a market re-solve.
"""
from __future__ import annotations

import glob
import os
from datetime import date

import numpy as np
import pandas as pd

TP_H = 0.5
GROUPS = ("hydro", "geothermal", "wind", "solar", "thermal", "cogen", "other")
SCOPES = ("hv", "ni", "nz")   # hv: SI offers limited by HVDC headroom; ni / nz: the two bounds
PROC = "data/processed/stackcf"


def fuel_group(fuel: str, station: str, cogen: set) -> str:
    if station in cogen:
        return "cogen"
    if fuel in ("gas", "coal", "diesel"):
        return "thermal"
    return fuel if fuel in GROUPS else "other"


def _take(price, qty, fuel, need, ascending=True, si=None, si_cap=np.inf):
    """Fill `need` MW from tranches in price order, taking at most si_cap MW from South Island tranches.
    Returns MW per group, the last price used and any shortfall."""
    out = dict.fromkeys(GROUPS, 0.0)
    if need <= 0 or len(qty) == 0:
        return out, np.nan, need if need > 0 else 0.0
    order = np.argsort(price, kind="stable")
    if not ascending:
        order = order[::-1]
    left, last, si_left = need, np.nan, si_cap
    for i in order:
        if qty[i] <= 0:
            continue
        x = min(qty[i], left)
        if si is not None and si[i]:
            x = min(x, si_left)
            if x <= 0:
                continue
            si_left -= x
        out[fuel[i]] += x
        left -= x
        last = price[i]
        if left <= 1e-9:
            break
    return out, last, left


def compute_day(d: date, co: pd.DataFrame, offers: pd.DataFrame, bt: pd.DataFrame, fleet: pd.DataFrame,
                cogen: set, island_of: dict, ep: pd.DataFrame | None = None, ref_nodes: dict | None = None,
                hv: pd.DataFrame | None = None, lim: tuple | None = None) -> pd.DataFrame:
    """One row per trading period. bt: battery rows (tp, discharge_mw, charge_mw) for the day."""
    if offers is None or offers.empty or bt is None or bt.empty:
        return pd.DataFrame()
    e = co[(co["kind"] == "energy") & ~co["flow"].astype(str).str.upper().str.startswith("OFF")].copy()
    e["poc"], e["unit"] = e["poc"].str.upper(), e["unit"].str.upper()
    clr = e.groupby(["tp", "poc", "unit"])["mw"].sum()
    poc_isl = e.groupby("poc")["island"].first().to_dict()

    o = offers.merge(fleet[["poc", "unit", "fuel", "station"]], on=["poc", "unit"], how="left")
    o["fuel"] = o["fuel"].fillna("other")
    o["station"] = o["station"].fillna("")
    o = o[o["fuel"] != "battery"]                                  # batteries are what we take out
    o["grp"] = [fuel_group(a, b, cogen) for a, b in zip(o["fuel"], o["station"])]
    o["isl"] = [poc_isl.get(p) or island_of.get(s) or "NI" for p, s in zip(o["poc"], o["station"])]
    o = o.sort_values(["tp", "poc", "unit", "price"], kind="stable")
    g = o.groupby(["tp", "poc", "unit"], sort=False)
    o["cum"] = g["mw"].cumsum()
    o["prev"] = o["cum"] - o["mw"]
    cap = np.where(o["fuel"].isin(["wind", "solar"]) & o["forecast"].notna(), o["forecast"], np.inf)
    o["eff"] = (np.minimum(o["cum"], cap) - o["prev"]).clip(lower=0)            # offered MW it could really produce
    c = clr.reindex(pd.MultiIndex.from_frame(o[["tp", "poc", "unit"]])).fillna(0).to_numpy()
    o["disp"] = np.minimum((c - o["prev"]).clip(lower=0), o["eff"])
    o["spare"] = o["eff"] - o["disp"]
    # Only offers on the right side of the node's price can move: an offer priced below the price that still
    # didn't run was held back by ramp, transmission or forecast limits and would not have run without the
    # batteries either; an offer priced above the price that ran was constrained on and would keep running.
    if ep is not None and not ep.empty:
        p = ep.assign(poc=ep["poc"].str.upper())[["tp", "poc", "price"]].rename(columns={"price": "node_px"})
        p["tp"] = pd.to_numeric(p["tp"])
        o = o.merge(p, on=["tp", "poc"], how="left")
        if ref_nodes:
            ref = {i: p[p["poc"] == str(n).upper()].set_index("tp")["node_px"] for i, n in ref_nodes.items()}
            gap = o["node_px"].isna()
            o.loc[gap, "node_px"] = [ref.get(i, pd.Series(dtype=float)).get(t, np.nan) for i, t in zip(o.loc[gap, "isl"], o.loc[gap, "tp"])]
        px_ok = o["node_px"].notna()
        o.loc[px_ok & (o["price"] < o["node_px"] - 0.01), "spare"] = 0.0
        o.loc[px_ok & (o["price"] > o["node_px"] + 0.01), "disp"] = 0.0

    b = bt.groupby("tp")[["discharge_mw", "charge_mw"]].sum()
    flow = hv.set_index("tp")["flow"].to_dict() if hv is not None and not hv.empty else {}
    ln, ls = lim if lim else (np.inf, np.inf)
    rows = []
    for tp, ot in o.groupby("tp"):
        dis = float(b["discharge_mw"].get(tp, 0.0)) if tp in b.index else 0.0
        chg = float(b["charge_mw"].get(tp, 0.0)) if tp in b.index else 0.0
        row = {"date": d, "tp": int(tp), "dis_mw": round(dis, 3), "chg_mw": round(chg, 3)}
        f = flow.get(tp, np.nan)
        row["flow_mw"] = None if np.isnan(f) else round(float(f), 1)
        for sc in SCOPES:
            if sc == "hv" and np.isnan(f):
                continue
            ox = ot if sc != "ni" else ot[ot["isl"] == "NI"]
            pr, gr = ox["price"].to_numpy(), ox["grp"].to_numpy()
            si = (ox["isl"] == "SI").to_numpy() if sc == "hv" else None
            # discharge: SI can send up to the northward headroom; charging: SI can cover it only as far as
            # the flow can still move south (back down the northward flow, then reverse)
            dcap = max(0.0, ln - f) if sc == "hv" else np.inf
            ccap = max(0.0, ls + f) if sc == "hv" else np.inf
            dout, dpx, dshort = _take(pr, ox["spare"].to_numpy(), gr, dis, True, si, dcap)
            cout, cpx, cshort = _take(pr, ox["disp"].to_numpy(), gr, chg, False, si, ccap)
            for k in GROUPS:
                row[f"{sc}_dis_{k}"] = round(dout[k], 3)
                row[f"{sc}_chg_{k}"] = round(cout[k], 3)
            row[f"{sc}_dis_px"] = None if np.isnan(dpx) else round(float(dpx), 2)
            row[f"{sc}_chg_px"] = None if np.isnan(cpx) else round(float(cpx), 2)
            row[f"{sc}_dis_short"] = round(dshort, 3)
        rows.append(row)
    return pd.DataFrame(rows)


def write_days(df: pd.DataFrame):
    for d, g in df.groupby("date"):
        d = str(d)
        os.makedirs(f"{PROC}/{d[:7]}", exist_ok=True)
        g.sort_values("tp").to_csv(f"{PROC}/{d[:7]}/{d}.csv.gz", index=False)


def done_days(require: str = "flow_mw") -> set:
    """Days already computed with the current method (files without the `require` column are redone)."""
    out = set()
    for f in glob.glob(f"{PROC}/*/*.csv.gz"):
        try:
            if require in pd.read_csv(f, nrows=0).columns:
                out.add(pd.Timestamp(os.path.basename(f)[:10]).date())
        except Exception:
            pass
    return out


def read_all() -> pd.DataFrame:
    files = sorted(glob.glob(f"{PROC}/*/*.csv.gz"))
    if not files:
        return pd.DataFrame()
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    df["date"] = df["date"].astype(str)
    return df


def publish(df: pd.DataFrame, out: str, market: pd.DataFrame | None = None, sep: dict | None = None):
    """Daily MWh per scope/direction/group, plus the battery MWh it is based on.

    The flow-based HVDC headroom misses the limits that actually bind most often (reserve cover, pole
    availability on the day). Where island prices show the link was full northwards (the battery page's price
    separation rule: NI above SI by min_gap and by min_ratio), the main estimate uses North Island offers only."""
    if df.empty:
        return
    df = df.copy()
    df["bind"] = 0.0
    if market is not None and not market.empty and sep:
        mk = market[["date", "tp", "ni_price", "si_price"]].copy()
        mk["date"] = mk["date"].astype(str)
        df = df.merge(mk, on=["date", "tp"], how="left")
        b = ((df["ni_price"] - df["si_price"]) >= sep.get("min_gap", 50)) & \
            (df["ni_price"] >= sep.get("min_ratio", 1.5) * df["si_price"].clip(lower=1))
        for k in ("dis", "chg"):
            for g in GROUPS:
                df.loc[b, f"hv_{k}_{g}"] = df.loc[b, f"ni_{k}_{g}"]
        df.loc[b, "hv_dis_px"] = df.loc[b, "ni_dis_px"]
        df["bind"] = b.astype(float)
    df["bind_dis_mw"] = df["dis_mw"] * df["bind"]
    for s in SCOPES:                   # older files may not have every scope yet
        for k in ("dis", "chg"):
            for g in GROUPS:
                if f"{s}_{k}_{g}" not in df:
                    df[f"{s}_{k}_{g}"] = np.nan
        for c in (f"{s}_dis_short", f"{s}_dis_px"):
            if c not in df:
                df[c] = np.nan
    cols = ["dis_mw", "chg_mw", "bind_dis_mw"] + [f"{s}_{k}_{g}" for s in SCOPES for k in ("dis", "chg") for g in GROUPS] + \
           [f"{s}_dis_short" for s in SCOPES]
    day = df.groupby("date")[cols].sum() * TP_H
    # discharge-weighted average of the counterfactual price (what price would have been without the batteries)
    for s in SCOPES:
        w = df["dis_mw"].where(df[f"{s}_dis_px"].notna(), 0)
        day[f"{s}_dis_px"] = (df[f"{s}_dis_px"].fillna(0) * w).groupby(df["date"]).sum() / w.groupby(df["date"]).sum().replace(0, np.nan)
    day = day.reset_index()
    import json
    rows = [[r[0]] + [None if (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 1) for v in r[1:]]
            for r in day.itertuples(index=False)]
    os.makedirs(out, exist_ok=True)
    with open(f"{out}/displace.json", "w") as fh:
        json.dump({"cols": ["date"] + [c.replace("_mw", "_mwh") for c in cols] + [f"{s}_dis_px" for s in SCOPES],
                   "groups": list(GROUPS), "rows": rows}, fh, separators=(",", ":"))
