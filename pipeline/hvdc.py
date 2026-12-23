"""HVDC transfer between the islands, per trading period, signed: positive = northward, negative = southward.

Daily estimate from EMI's dispatch nodal volumes (every node carries its island):
  ni_net = NI generation - NI load   (negative when the NI imports)
  si_net = SI generation - SI load   (positive when the SI exports)
  flow   = -ni_net : what crossed the link to meet NI demand (net of NI losses). si_net - flow ~ losses.
Monthly cross-check against EMI's metered HVDC flows (Metered_data/HVDC_Flows, ~3 weeks after month end):
  northward received = HAY2201 injection, southward received = BEN2201 injection.

Transfer limits (for the battery counterfactual): the highest flow seen in each direction over the trailing
90 days (a proxy for what the poles in service could carry), capped by config, with a configured floor for
the southward direction, which is rarely used hard enough to observe its limit.
"""
from __future__ import annotations

import glob
import json
import os
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import emi

PROC = "data/processed/hvdc"
CHECK = "data/processed/hvdc_check.json"
METER_DIR = "Datasets/Wholesale/Metered_data/HVDC_Flows/"


def compute_day(d: date) -> pd.DataFrame | None:
    df = emi.load("nodal_volumes", d, ["date", "tp", "interval", "poc", "island", "load_mw", "gen_mw"])
    if df is None or "island" not in df.columns:
        return None
    if "date" in df.columns:
        df = df[df["date"] == d]
    df = df.dropna(subset=["island"])
    df[["load_mw", "gen_mw"]] = df[["load_mw", "gen_mw"]].fillna(0)
    df["tp"] = pd.to_numeric(df["tp"], errors="coerce")
    key = "interval" if "interval" in df.columns else "tp"
    n = df.groupby("tp")[key].nunique().clip(lower=1)
    g = df.groupby(["tp", "island"])[["gen_mw", "load_mw"]].sum()
    net = (g["gen_mw"] - g["load_mw"]).unstack().reindex(columns=["NI", "SI"]).fillna(0)
    net = net.div(n, axis=0)
    out = pd.DataFrame({"date": d, "tp": net.index.astype(int), "ni_net": net["NI"].round(1).values,
                        "si_net": net["SI"].round(1).values})
    out["flow"] = (-out["ni_net"]).round(1)
    return out


def write_days(df: pd.DataFrame):
    for d, g in df.groupby("date"):
        d = str(d)
        os.makedirs(f"{PROC}/{d[:7]}", exist_ok=True)
        g.sort_values("tp").to_csv(f"{PROC}/{d[:7]}/{d}.csv.gz", index=False)


def done_days() -> set:
    return {pd.Timestamp(os.path.basename(f)[:10]).date() for f in glob.glob(f"{PROC}/*/*.csv.gz")}


def read_all() -> pd.DataFrame:
    files = sorted(glob.glob(f"{PROC}/*/*.csv.gz"))
    if not files:
        return pd.DataFrame(columns=["date", "tp", "ni_net", "si_net", "flow"])
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


def limits(hv: pd.DataFrame, settings: dict) -> dict:
    """date -> (north_limit, south_limit) in MW, from the trailing 90 days of observed flow."""
    cfg = settings.get("hvdc", {}) or {}
    cap_n, cap_s = cfg.get("north_max_mw", 1200), cfg.get("south_max_mw", 850)
    floor_s = cfg.get("south_floor_mw", 400)
    if hv.empty:
        return {}
    day = hv.groupby("date")["flow"].agg(nmax="max", smax="min")
    day.index = pd.to_datetime(day.index)
    day = day.asfreq("D")
    n = day["nmax"].rolling(90, min_periods=1).max().clip(upper=cap_n)
    s = (-day["smax"]).rolling(90, min_periods=1).max().clip(lower=floor_s, upper=cap_s)
    return {k.date(): (float(a), float(b)) for k, a, b in zip(day.index, n, s) if np.isfinite(a)}


def metered_check(hv: pd.DataFrame, warnings: list) -> dict:
    """Estimated vs metered GWh per month and direction."""
    try:
        res = json.load(open(CHECK))
    except (FileNotFoundError, ValueError):
        res = {}
    if hv.empty:
        return res
    names = emi.list_blobs(METER_DIR)
    for m in sorted({str(d)[:7] for d in hv["date"]}):
        if m in res:
            continue
        f = [x for x in names if x.rsplit("/", 1)[-1].startswith(m.replace("-", "")) and x.lower().endswith(".csv")]
        if not f:
            continue
        try:
            raw = emi.read_csv(f[0])
            tps = [c for c in raw.columns if re.fullmatch(r"(?i)tp\d+", str(c))]
            raw["_gwh"] = raw[tps].apply(pd.to_numeric, errors="coerce").sum(axis=1) / 1e6
            poc = raw["POC"].astype(str).str.upper()
            inj = raw["Flow_Direction"].astype(str).str.upper().str.startswith("I")
            north_m = raw[inj & poc.str.startswith("HAY")]["_gwh"].sum()
            south_m = raw[inj & poc.str.startswith("BEN")]["_gwh"].sum()
            h = hv[[str(d)[:7] == m for d in hv["date"]]]
            north_e = h["flow"].clip(lower=0).sum() * 0.5 / 1000
            south_e = (-h["flow"]).clip(lower=0).sum() * 0.5 / 1000
            res[m] = {"days": int(h["date"].nunique()), "north_est": round(north_e, 1), "north_metered": round(north_m, 1),
                      "south_est": round(south_e, 1), "south_metered": round(south_m, 1)}
        except Exception as ex:
            warnings.append(f"HVDC metered check {m}: {type(ex).__name__}: {ex}")
        finally:
            emi.clear_cache()
    os.makedirs(os.path.dirname(CHECK), exist_ok=True)
    with open(CHECK, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    return res
