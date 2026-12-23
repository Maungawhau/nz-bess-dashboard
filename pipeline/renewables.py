"""Renewables page: wind, solar, geothermal and hydro from the same EMI files the battery pipeline reads.

Per trading day we keep, for every generating station (a PlantName in EMI's dispatched-plant list):
  half-hourly rows (tp >= 1): cleared MW, the station's revenue-weighted node price, and for wind/solar the
                              offered "forecast of generation potential" (used to estimate curtailment);
  one capacity row (tp == 0): nameplate MW in service that day, and the sum/count of the station's node price
                              over ALL trading periods (so TWAP is time-weighted, not output-weighted).
Everything on the page is rebuilt from these rows by publish(): daily station sums, half-hourly fuel mix,
monthly average-day profiles, monthly correlation statistics, rolling hydro response and low-output events.

Sources (all public, no key):
  ClearedOffers            cleared generation per unit per 5-minute interval (averaged to half-hours)
  FinalEnergyPrices        nodal prices per half-hour (interim files used until final)
  Offers                   ForecastOfGenerationPotentialMegawatts on wind/solar energy offers (latest offer per TP)
  DispatchedGenerationPlant  plant name, fuel, technology, nameplate MW, commissioning date per POC/unit
  Generation_MD            monthly metered generation - used only as a cross-check (data-quality panel)
"""
from __future__ import annotations

import glob
import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import emi

TP_H = 0.5
FUEL = {"WIN": "wind", "SOL": "solar", "GEO": "geothermal", "HYD": "hydro", "GAS": "gas", "CLG": "coal",
        "DSL": "diesel", "ELE": "battery"}
THERMAL = ("gas", "coal", "diesel")                     # flexible thermal; cogeneration plants are split out
FOCUS = ("wind", "solar", "geothermal")                 # one tab each, per-farm detail
FUELS = ("hydro", "geothermal", "wind", "solar", "gas", "coal", "diesel", "cogen", "battery", "other")
AGG = ("wind", "solar", "geothermal", "hydro", "thermal", "cogen", "battery", "intermittent")
REGIONS = ("NZ", "NI", "SI")
FLEET_DIR = "Datasets/Wholesale/Generation/GenerationFleet/Existing/"
GENMD_DIR = "Datasets/Wholesale/Generation/Generation_MD/"
PROC = "data/processed/ren"
GENMD_FILE = "data/processed/genmd_check.json"
OUT = "docs/data/ren"


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "unknown"


# ---------------------------------------------------------------------------
# Plant list
# ---------------------------------------------------------------------------

def load_fleet(overrides: dict | None = None) -> pd.DataFrame | None:
    """One row per POC/unit (current owner): poc, unit, name, station, fuel, tech, operator, commissioned,
    decommissioned, mw. Overrides from config/renewables.yaml are keyed 'POC/UNIT'."""
    names = sorted(n for n in emi.list_blobs(FLEET_DIR) if n.lower().endswith(".csv"))
    if not names:
        return None
    raw = emi.read_csv(names[-1])
    look = {emi._norm(c): c for c in raw.columns}

    def col(*cands, default=np.nan):
        for c in cands:
            if emi._norm(c) in look:
                return raw[look[emi._norm(c)]]
        return pd.Series(default, index=raw.index)

    f = pd.DataFrame({
        "name": col("PlantName").astype(str).str.strip(),
        "poc": col("PointOfConnectionCode", "PointOfConnection").astype(str).str.strip().str.upper(),
        "unit": col("UnitCode", "Unit").astype(str).str.strip().str.upper(),
        "fuel_code": col("FuelCode").fillna("").astype(str).str.strip().str.upper(),
        "tech": col("TechnologyCode").fillna("").astype(str).str.strip().str.upper(),
        "operator": col("PlantOperator", "PlantOperatorCode").fillna("").astype(str).str.strip(),
        "commissioned": pd.to_datetime(col("DateCommissioned"), errors="coerce"),
        "decommissioned": pd.to_datetime(col("DateDecommissioned"), errors="coerce"),
        "mw": pd.to_numeric(col("NameplateMegawatts"), errors="coerce"),
        "eff_start": pd.to_datetime(col("EffectiveStartDate"), errors="coerce"),
    })
    f = f.sort_values("eff_start", na_position="first").drop_duplicates(["poc", "unit"], keep="last")
    f["fuel"] = f["fuel_code"].map(FUEL).fillna("other")
    f["station"] = f["name"].map(slug)
    for key, o in (overrides or {}).items():
        poc, unit = [x.strip().upper() for x in key.split("/")]
        m = (f["poc"] == poc) & (f["unit"] == unit)
        row = {"poc": poc, "unit": unit, "name": o.get("name", unit), "fuel": o.get("fuel", "other"),
               "mw": o.get("mw", np.nan), "operator": o.get("operator", ""),
               "commissioned": pd.to_datetime(o.get("commissioned"), errors="coerce"), "decommissioned": pd.NaT}
        row["station"] = o.get("station", slug(row["name"]))
        if m.any():
            for k in ("name", "fuel", "mw", "operator", "station", "commissioned"):
                if k in o or k == "station":
                    f.loc[m, k] = row[k]
        else:
            f = pd.concat([f, pd.DataFrame([row])], ignore_index=True)
    return f.reset_index(drop=True)


def station_meta(fleet: pd.DataFrame) -> dict:
    out = {}
    for s, g in fleet.groupby("station"):
        out[s] = {"name": g["name"].iloc[0], "fuel": g["fuel"].mode().iloc[0], "operator": g["operator"].iloc[-1],
                  "commissioned": str(g["commissioned"].min().date()) if g["commissioned"].notna().any() else None,
                  "units": sorted(f"{p}/{u}" for p, u in zip(g["poc"], g["unit"]))}
    return out


# ---------------------------------------------------------------------------
# One trading day
# ---------------------------------------------------------------------------

def read_energy_offers(d: date) -> pd.DataFrame | None:
    """Latest energy offer tranches for every generating unit: tp, poc, unit, price, mw, forecast."""
    path = emi.find_file("offers", d)
    if path is None:
        return None
    emi.read_csv(path, nrows=1)                          # make sure it is in the local cache
    local = os.path.join(emi.LOCAL_DIR or emi.CACHE_DIR, path)
    want = ["tp", "poc", "unit", "product", "is_latest", "price", "mw", "forecast"]
    parts = []
    for ch in pd.read_csv(local, chunksize=500_000, low_memory=False, usecols=emi.usecols_for(want)):
        ch = emi.resolve(ch, want)
        for c in ("poc", "unit", "product", "is_latest"):
            ch[c] = ch[c].fillna("").astype(str).str.strip().str.upper() if c in ch else ""
        ch = ch[ch["product"].str.startswith("ENERGY") & ch["is_latest"].str.startswith("Y")]
        if "forecast" not in ch:
            ch["forecast"] = np.nan
        parts.append(ch[["tp", "poc", "unit", "price", "mw", "forecast"]])
    if not parts:
        return pd.DataFrame(columns=["tp", "poc", "unit", "price", "mw", "forecast"])
    o = pd.concat(parts, ignore_index=True)
    for c in ("tp", "price", "mw", "forecast"):
        o[c] = pd.to_numeric(o[c], errors="coerce")
    return o.dropna(subset=["tp", "price", "mw"])


def forecast_from(offers: pd.DataFrame | None, units: set) -> pd.DataFrame | None:
    """Offered forecast of generation potential per tp/poc/unit (wind and solar offer this)."""
    if offers is None:
        return None
    f = offers[offers["forecast"].notna()]
    f = f[np.array([(p, u) in units for p, u in zip(f["poc"], f["unit"])], dtype=bool)]
    if f.empty:
        return pd.DataFrame(columns=["tp", "poc", "unit", "pot"])
    return f.groupby(["tp", "poc", "unit"], as_index=False)["forecast"].max().rename(columns={"forecast": "pot"})


def read_forecast(d: date, units: set) -> pd.DataFrame | None:
    return forecast_from(read_energy_offers(d), units)


def compute_day(d: date, co: pd.DataFrame, ep: pd.DataFrame, fleet: pd.DataFrame, settings: dict,
                forecast: pd.DataFrame | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Rows for one trading day: date, tp, station, island, mw, price, pot, cap, psum, n (see module doc)."""
    warn: list[str] = []
    e = co[(co["kind"] == "energy") & ~co["flow"].astype(str).str.upper().str.startswith("OFF")].copy()
    e["poc"], e["unit"] = e["poc"].str.upper(), e["unit"].str.upper()
    e = e.groupby(["tp", "poc", "unit"], as_index=False).agg(island=("island", "first"), mw=("mw", "sum"))
    isl_of = e.groupby("poc")["island"].first().to_dict()

    if forecast is not None and not forecast.empty:          # outer: a farm offered but cleared at zero
        forecast = forecast.copy()
        forecast["tp"] = forecast["tp"].astype("Int64")
        e["tp"] = e["tp"].astype("Int64")
        e = e.merge(forecast, on=["tp", "poc", "unit"], how="outer")
        e["mw"] = e["mw"].fillna(0.0)
        e["island"] = e["island"].fillna(e["poc"].map(isl_of))
    else:
        e["pot"] = np.nan

    f = fleet[["poc", "unit", "station", "fuel"]]
    e = e.merge(f, on=["poc", "unit"], how="left")
    e["_miss"] = e["station"].isna()
    miss = e["_miss"]
    for (p, u), g in e[miss].groupby(["poc", "unit"]):
        if g["mw"].sum() > 0:
            warn.append(f"Unit {p}/{u} is not in EMI's plant list - shown as 'other' (map it in config/renewables.yaml)")
    e.loc[miss, "station"] = "unit-" + e.loc[miss, "unit"].str.lower()
    e.loc[miss, "fuel"] = "other"
    e.loc[~e["fuel"].isin(["wind", "solar"]), "pot"] = np.nan

    # prices at each unit's node; island reference node where a node has no price
    p = ep.assign(poc=ep["poc"].str.upper())
    p["tp"] = p["tp"].astype("Int64")
    e["tp"] = e["tp"].astype("Int64")
    e = e.merge(p, on=["tp", "poc"], how="left")
    refp = {i: p[p["poc"] == str(n).upper()].set_index("tp")["price"] for i, n in settings["reference_nodes"].items()}
    gap = e["price"].isna()
    if gap.any():
        e.loc[gap, "price"] = [refp.get(i, pd.Series(dtype=float)).get(t, np.nan)
                               for i, t in zip(e.loc[gap, "island"], e.loc[gap, "tp"])]
    e["rev"] = e["mw"] * e["price"]

    g = e.groupby(["tp", "station"]).agg(island=("island", "first"), mw=("mw", "sum"), rev=("rev", "sum"),
                                         pmean=("price", "mean"), pot=("pot", lambda s: s.sum(min_count=1)))
    g = g.reset_index()
    g["price"] = np.where(g["mw"] > 0.01, g["rev"] / g["mw"].where(g["mw"] > 0.01), g["pmean"])
    g = g[(g["mw"] > 0.01) | (g["pot"] > 0.01)]
    hh = g[["tp", "station", "island", "mw", "price", "pot"]]

    # capacity in service + time-weighted node price, per station (also for stations that did not run)
    u = fleet.copy()
    gen_today = set(zip(e.loc[e["mw"] > 0, "poc"], e.loc[e["mw"] > 0, "unit"]))
    day0 = pd.Timestamp(d)
    on = u["commissioned"].isna() | (u["commissioned"] <= day0)
    on |= np.array([(a, b) in gen_today for a, b in zip(u["poc"], u["unit"])], dtype=bool)
    on &= u["decommissioned"].isna() | (u["decommissioned"] > day0)
    u = u[on]
    cap = u.groupby(["station", "unit"])["mw"].max().groupby("station").sum()   # one unit split across POCs counts once
    pocs = u.groupby("station")["poc"].apply(set).to_dict()
    for s, gg in e[e["_miss"]].groupby("station"):
        pocs[s] = set(gg["poc"])
        cap.loc[s] = np.nan
    piv = p.pivot_table(index="tp", columns="poc", values="price", aggfunc="mean")
    rows = []
    for s, ps in pocs.items():
        have = [x for x in ps if x in piv.columns]
        isl = next((isl_of[x] for x in ps if x in isl_of), None)
        if have:
            series = piv[have].mean(axis=1)
        else:
            node = str(settings["reference_nodes"].get(isl or "NI", "")).upper()
            series = piv[node] if node in piv.columns else pd.Series(dtype=float)
        series = series.dropna()
        rows.append({"tp": 0, "station": s, "island": isl, "cap": cap.get(s, np.nan),
                     "psum": float(series.sum()), "n": int(len(series))})
    caps = pd.DataFrame(rows)
    out = pd.concat([caps, hh], ignore_index=True)
    out.insert(0, "date", d)
    return out[["date", "tp", "station", "island", "mw", "price", "pot", "cap", "psum", "n"]], warn


# ---------------------------------------------------------------------------
# Storage: one small file per trading day (only re-processed days change in git)
# ---------------------------------------------------------------------------

def write_days(df: pd.DataFrame):
    for d, g in df.groupby("date"):
        d = str(d)
        os.makedirs(f"{PROC}/{d[:7]}", exist_ok=True)
        g = g.sort_values(["tp", "station"]).copy()
        for c, n in (("mw", 2), ("price", 2), ("pot", 2), ("cap", 1), ("psum", 2)):
            g[c] = g[c].astype(float).round(n)
        g.to_csv(f"{PROC}/{d[:7]}/{d}.csv.gz", index=False)


def read_all() -> pd.DataFrame:
    files = sorted(glob.glob(f"{PROC}/*/*.csv.gz"))
    if not files:
        return pd.DataFrame(columns=["date", "tp", "station", "island", "mw", "price", "pot", "cap", "psum", "n"])
    df = pd.concat([pd.read_csv(f, dtype={"station": str, "island": str}) for f in files], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


def done_days() -> set:
    return {pd.Timestamp(os.path.basename(f)[:10]).date() for f in glob.glob(f"{PROC}/*/*.csv.gz")}


# ---------------------------------------------------------------------------
# Generation_MD cross-check (monthly metered data, published ~5 weeks after month end)
# ---------------------------------------------------------------------------

def genmd_check(ren: pd.DataFrame, fleet: pd.DataFrame, warnings: list) -> dict:
    """Dispatched MWh vs metered MWh by fuel, at the POCs that host dispatched units. One entry per month."""
    try:
        res = json.load(open(GENMD_FILE))
    except (FileNotFoundError, ValueError):
        res = {}
    if ren.empty:
        return res
    months = sorted({str(d)[:7] for d in ren["date"]})
    names = emi.list_blobs(GENMD_DIR)
    hh = ren[ren["tp"] > 0]
    st_poc = fleet.groupby("station")["poc"].apply(set).to_dict()
    fuel_of = fleet.groupby("station")["fuel"].first().to_dict()
    for m in months:
        if res.get(m, {}).get("version") == 2:
            continue
        stamp = m.replace("-", "")
        f = [n for n in names if n.rsplit("/", 1)[-1].startswith(stamp) and n.lower().endswith(".csv")]
        if not f:
            continue
        days_have = {d for d in ren["date"] if str(d)[:7] == m}
        try:
            raw = emi.read_csv(f[0])
            look = {emi._norm(c): c for c in raw.columns}
            pc = next(look[k] for k in look if k in ("poccode", "poc", "pointofconnection", "pointofconnectioncode"))
            fc = next(look[k] for k in look if k in ("fuelcode", "fuel"))
            dc = next(look[k] for k in look if k in ("tradingdate", "date"))
            tps = [c for c in raw.columns if re.fullmatch(r"(?i)tp\d+", str(c))]
            raw["_d"] = emi.parse_dates(raw[dc])
            raw = raw[raw["_d"].isin(days_have)]
            raw["_mwh"] = raw[tps].apply(pd.to_numeric, errors="coerce").sum(axis=1) / 1000.0
            raw["_fuel"] = raw[fc].astype(str).str.strip().str.upper().str[:3].map(FUEL).fillna("other")   # "Hydro"/"HYD" etc.
            raw["_poc"] = raw[pc].astype(str).str.upper()
            sub = hh[hh["date"].isin(days_have)].assign(mwh=lambda x: x["mw"] * TP_H)
            sub["fuel"] = sub["station"].map(fuel_of).fillna("other")
            entry = {"days": len(days_have), "version": 2}
            for fuel in ("wind", "solar", "geothermal", "hydro"):
                pocs = set().union(*[st_poc[s] for s in st_poc if fuel_of.get(s) == fuel]) if st_poc else set()
                metered = raw[(raw["_fuel"] == fuel) & raw["_poc"].isin(pocs)]["_mwh"].sum()
                disp = sub[sub["fuel"] == fuel]["mwh"].sum()
                entry[fuel] = {"dispatched": round(float(disp), 0), "metered": round(float(metered), 0),
                               "ratio": round(float(disp / metered), 4) if metered else None}
            res[m] = entry
        except Exception as ex:   # never break the night over a cross-check
            warnings.append(f"Generation_MD check {m}: {type(ex).__name__}: {ex}")
        finally:
            emi.clear_cache()
    os.makedirs(os.path.dirname(GENMD_FILE), exist_ok=True)
    with open(GENMD_FILE, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    return res


# ---------------------------------------------------------------------------
# Dashboard files
# ---------------------------------------------------------------------------

def _r(x, sig=4):
    """Round to significant figures (keeps month files small; ample for correlations)."""
    x = np.asarray(x, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        mag = np.where(x == 0, 0, np.floor(np.log10(np.abs(x))))
    f = 10.0 ** (sig - 1 - mag)
    return (np.round(x * f) / f).tolist()


def _dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(obj, fh, separators=(",", ":"), default=str)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """(start, end) index pairs of consecutive True values."""
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        if not v and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(mask) - 1))
    return out


def publish(ren: pd.DataFrame, market: pd.DataFrame, settings: dict, smeta: dict, warnings: list,
            genmd: dict | None = None, out: str = OUT, hv: pd.DataFrame | None = None, hv_check: dict | None = None):
    if ren.empty:
        return
    rs = settings.get("renewables", {})
    caps = ren[ren["tp"] == 0].copy()
    hh = ren[ren["tp"] > 0].copy()
    hh["tp"] = hh["tp"].astype(int)
    hh["pot"] = pd.to_numeric(hh["pot"], errors="coerce")

    # ---- stations ----
    isl = pd.concat([hh[["station", "island"]], caps[["station", "island"]]]).dropna()
    isl = isl.groupby("station")["island"].agg(lambda s: s.mode().iloc[0]).to_dict()
    last = max(ren["date"])
    cap_last = caps.sort_values("date").groupby("station")["cap"].last()
    first_seen = hh[hh["mw"] > 0.5].groupby("station")["date"].min()
    # EMI's plant list often has no commissioning date for brand-new farms: count their capacity from first output
    undated = {k for k, v in smeta.items() if not v.get("commissioned")}
    fs = caps["station"].map(first_seen)
    pre = caps["station"].isin(undated) & (fs.isna() | (caps["date"] < fs))
    caps.loc[pre, "cap"] = np.nan
    cap_last = caps.sort_values("date").groupby("station")["cap"].last()
    stations = []
    for s in sorted(set(hh["station"]) | set(caps["station"])):
        m = smeta.get(s, {"name": s.replace("unit-", "").upper(), "fuel": "other", "operator": "", "commissioned": None, "units": []})
        stations.append({"id": s, "name": m["name"], "fuel": m["fuel"], "island": isl.get(s, "NI"),
                         "operator": m.get("operator", ""), "commissioned": m.get("commissioned"),
                         "mw": None if pd.isna(cap_last.get(s, np.nan)) else round(float(cap_last.get(s)), 1),
                         "first_seen": str(first_seen[s]) if s in first_seen else None, "units": m.get("units", [])})
    cogen = set(rs.get("cogeneration", []) or [])
    for x in stations:                     # industrial cogeneration runs on heat demand, not price: its own group
        if x["id"] in cogen:
            x["fuel"] = "cogen"
    S = {x["id"]: x for x in stations}
    fuel_of = {k: v["fuel"] for k, v in S.items()}
    isl_of = {k: v["island"] for k, v in S.items()}
    hh["fuel"] = hh["station"].map(fuel_of)
    hh["isl"] = hh["station"].map(isl_of)

    # ---- daily per station ----
    hh["mwh"] = hh["mw"] * TP_H
    hh["rev"] = hh["mwh"] * hh["price"]
    hh["pot_mwh"] = hh["pot"] * TP_H
    hh["cur_mwh"] = (hh["pot"] - hh["mw"]).clip(lower=0) * TP_H
    dd = hh.groupby(["date", "station"])[["mwh", "rev", "pot_mwh", "cur_mwh"]].sum(min_count=1).reset_index()
    dd = caps[["date", "station", "cap", "psum", "n"]].merge(dd, on=["date", "station"], how="outer")
    dd[["mwh", "rev"]] = dd[["mwh", "rev"]].fillna(0)
    dd = dd.sort_values(["date", "station"])
    daily = {"cols": ["date", "station", "mwh", "rev", "psum", "n", "pot_mwh", "cur_mwh", "cap"], "rows": []}
    for r in dd.itertuples(index=False):
        daily["rows"].append([str(r.date), r.station, round(r.mwh, 1), round(r.rev), _nz(r.psum, 1), _nz(r.n, 0),
                              _nz(r.pot_mwh, 1), _nz(r.cur_mwh, 1), _nz(r.cap, 1)])

    # ---- half-hourly fuel mix and day files ----
    mix = hh.groupby(["date", "tp", "isl", "fuel"])["mw"].sum().reset_index()
    focus = hh[hh["fuel"].isin(FOCUS)]
    for d, g in mix.groupby("date"):
        st = focus[focus["date"] == d]
        _dump(f"{out}/day/{d}.json", {
            "mix": [[int(r.tp), r.isl, r.fuel, round(r.mw, 1)] for r in g.itertuples()],
            "st": [[int(r.tp), r.station, round(r.mw, 1), None if pd.isna(r.pot) else round(r.pot, 1)] for r in st.itertuples()]})

    # ---- wide half-hourly matrix: series for profiles and correlations ----
    idx = mix[["date", "tp"]].drop_duplicates().sort_values(["date", "tp"])
    idx = pd.MultiIndex.from_frame(idx)
    agg = {}
    fm = mix.pivot_table(index=["date", "tp"], columns=["isl", "fuel"], values="mw", aggfunc="sum").reindex(idx).fillna(0)

    def fuel_series(fuels, region):
        cols = [c for c in fm.columns if c[1] in fuels and (region == "NZ" or c[0] == region)]
        return fm[cols].sum(axis=1) if cols else pd.Series(0.0, index=idx)

    groups = {"thermal": THERMAL, "intermittent": ("wind", "solar")}
    for f in AGG + tuple(x for x in FUELS if x not in AGG):
        for r in REGIONS:
            agg[f"@{f}:{r}"] = fuel_series(groups.get(f, (f,)), r)
    A = pd.DataFrame(agg)
    # HVDC: import/export per island, kept apart so a month with flow both ways doesn't cancel out
    if hv is not None and not hv.empty:
        h = hv.set_index(["date", "tp"]).reindex(idx)
        flow, si = h["flow"].fillna(0), h["si_net"].fillna(0)
        A["@hvdc_in:NI"], A["@hvdc_out:NI"] = flow.clip(lower=0), (-flow).clip(lower=0)
        A["@hvdc_out:SI"], A["@hvdc_in:SI"] = si.clip(lower=0), (-si).clip(lower=0)
    stn_cols = sorted(s for s in S if S[s]["fuel"] in FOCUS + ("hydro",))
    W = hh[hh["station"].isin(stn_cols)].pivot_table(index=["date", "tp"], columns="station", values="mw",
                                                      aggfunc="sum").reindex(idx).fillna(0)
    W = W.reindex(columns=stn_cols, fill_value=0)
    corr_series = [s for s in stn_cols] + [f"@{f}:{r}" for f in AGG for r in REGIONS]
    prof_series = [s for s in stn_cols if S[s]["fuel"] in FOCUS] + list(A.columns)
    X = pd.concat([W, A], axis=1)
    X["_m"] = [str(d)[:7] for d in X.index.get_level_values(0)]
    months = sorted(X["_m"].unique())
    for mth in months:
        xm = X[X["_m"] == mth]
        tp = xm.index.get_level_values(1)
        pr = xm[prof_series][tp <= 48].groupby(tp[tp <= 48]).mean().reindex(range(1, 49)).fillna(0)
        M = xm[corr_series].to_numpy(dtype=float)
        mean = M.mean(axis=0)
        C = (M - mean).T @ (M - mean)
        iu = np.triu_indices(len(corr_series))
        th = hh[(hh["fuel"].isin(THERMAL)) & (hh["date"].map(lambda d: str(d)[:7]) == mth)]
        thermal = {"on": {r: round(float((xm[f"@thermal:{r}"] > 20).mean()), 3) for r in REGIONS},
                   "avg_mw": {r: round(float(xm[f"@thermal:{r}"].mean()), 1) for r in REGIONS},
                   "gwh": {k: round(float(v), 2) for k, v in (th.groupby("station")["mw"].sum() * TP_H / 1000).items() if v > 0.005}}
        _dump(f"{out}/month/{mth}.json", {
            "thermal": thermal,
            "profile": {k: [round(v, 1) for v in pr[k].tolist()] for k in prof_series},
            "corr": {"n": int(len(M)), "mean": _r(mean), "C": _r(C[iu])}})

    # ---- rolling 30-day hydro / thermal response to wind+solar (half-hourly basis) ----
    I, H, T = A["@intermittent:NZ"], A["@hydro:NZ"], A["@thermal:NZ"]
    day = pd.DataFrame({"n": 1, "i": I, "h": H, "t": T, "ii": I * I, "hh": H * H, "tt": T * T, "ih": I * H, "it": I * T})
    day = day.groupby(level=0).sum()
    roll = day.rolling(rs.get("rolling_days", 30), min_periods=rs.get("rolling_days", 30) // 2).sum()
    rolling = []
    for d, r in roll.iterrows():
        vi = r.ii - r.i ** 2 / r.n if r.n else np.nan
        out_r = [str(d)]
        for y, yy, xy in (("h", "hh", "ih"), ("t", "tt", "it")):
            vy = r[yy] - r[y] ** 2 / r.n if r.n else np.nan
            cxy = r[xy] - r.i * r[y] / r.n if r.n else np.nan
            ok = vi > 1e-6 and vy > 1e-6
            out_r += [round(cxy / np.sqrt(vi * vy), 3) if ok else None, round(cxy / vi, 3) if ok else None]
        rolling.append(out_r)

    # ---- low-output events ----
    lows = _lows(hh, caps, A, market, S, rs)

    # ---- data quality ----
    s0 = pd.Timestamp(settings["start_date"]).date()
    have = set(ren["date"])
    missing = [str(s0 + timedelta(days=i)) for i in range((last - s0).days + 1) if s0 + timedelta(days=i) not in have]
    # new = commissioned during (or just before) the history; peakers that simply hadn't run yet are not new
    cutoff = str(s0 - timedelta(days=60))
    new = [{"id": x["id"], "name": x["name"], "fuel": x["fuel"], "first_seen": x["first_seen"], "mw": x["mw"], "commissioned": x["commissioned"]}
           for x in stations if x["first_seen"] and ((x["commissioned"] or "") >= cutoff
                                                     or (not x["commissioned"] and x["first_seen"] > str(s0 + timedelta(days=60))))]
    quality = {"first": str(min(have)), "last": str(last), "days": len(have), "missing": missing,
               "unmapped": sorted({w for w in warnings if "not in EMI's plant list" in w})[:30],
               "new_stations": sorted(new, key=lambda x: x["first_seen"]), "genmd": genmd or {}, "hvdc": hv_check or {},
               "warnings": sorted({w for w in warnings if "not in EMI's plant list" not in w})[-40:]}

    meta = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "first_date": str(min(have)), "last_date": str(last), "stations": stations,
            "corr_series": corr_series, "months": months, "fuels": list(FUELS), "quality": quality,
            "settings": {k: rs.get(k) for k in ("lull_cf", "lull_hours", "geo_outage_cf")}}
    _dump(f"{out}/meta.json", meta)
    _dump(f"{out}/daily.json", daily)
    _dump(f"{out}/rolling.json", {"cols": ["date", "r_hydro", "slope_hydro", "r_thermal", "slope_thermal"], "rows": rolling})
    _dump(f"{out}/lows.json", lows)
    print(f"renewables: published {len(stations)} stations, {len(months)} months, {len(have)} days")


def _nz(v, d):
    if v is None or (isinstance(v, float) and not np.isfinite(v)) or pd.isna(v):
        return None
    return int(round(v)) if d == 0 else round(float(v), d)


def _lows(hh, caps, A, market, S, rs) -> dict:
    """Wind lulls (fleet CF below a threshold for hours), weak solar days, geothermal outages/derates."""
    out = {"wind": [], "solar": [], "geothermal": []}
    cap_day = caps.assign(fuel=caps["station"].map(lambda s: S.get(s, {}).get("fuel")),
                          isl=caps["station"].map(lambda s: S.get(s, {}).get("island")))
    price = None
    if market is not None and not market.empty:
        mk = market.copy()
        mk["date"] = pd.to_datetime(mk["date"]).dt.date
        price = mk.set_index(["date", "tp"])
    lull_cf, lull_h = rs.get("lull_cf", 0.10), rs.get("lull_hours", 6)
    for r in REGIONS:
        c = cap_day[(cap_day["fuel"] == "wind") & ((cap_day["isl"] == r) if r != "NZ" else True)]
        cap = c.groupby("date")["cap"].sum()
        mw = A[f"@wind:{r}"]
        cf = mw / mw.index.get_level_values(0).map(cap).astype(float)
        cf = cf.replace([np.inf, -np.inf], np.nan)
        for a, b in _runs((cf < lull_cf).fillna(False).to_numpy()):
            n = b - a + 1
            if n * TP_H < lull_h:
                continue
            seg = cf.iloc[a:b + 1]
            keys = list(seg.index)
            pr = None
            if price is not None:
                p = price.reindex(keys)
                col = {"NI": ["ni_price"], "SI": ["si_price"], "NZ": ["ni_price", "si_price"]}[r]
                col = [x for x in col if x in p]
                pr = round(float(p[col].mean(axis=1).mean()), 0) if col and p[col].notna().any().any() else None
            out["wind"].append({"region": r, "start": [str(keys[0][0]), int(keys[0][1])], "end": [str(keys[-1][0]), int(keys[-1][1])],
                                "hours": n * TP_H, "cf": round(float(seg.mean()), 3), "price": pr})
    out["wind"].sort(key=lambda x: -x["hours"])
    # solar: days below half the trailing 30-day median capacity factor
    for r in REGIONS:
        c = cap_day[(cap_day["fuel"] == "solar") & ((cap_day["isl"] == r) if r != "NZ" else True)]
        cap = c.groupby("date")["cap"].sum()
        mwh = (A[f"@solar:{r}"] * TP_H).groupby(level=0).sum()
        cf = (mwh / (cap.reindex(mwh.index) * 24)).replace([np.inf, -np.inf], np.nan)
        med = cf.rolling(30, min_periods=10).median().shift(1)
        for d in cf.index[(cf < 0.5 * med).fillna(False)]:
            out["solar"].append({"region": r, "date": str(d), "cf": round(float(cf[d]), 3), "median": round(float(med[d]), 3)})
    # geothermal: consecutive days a station ran below a share of its own median daily capacity factor
    geo = caps[caps["station"].map(lambda s: S.get(s, {}).get("fuel")) == "geothermal"]
    gm = hh[hh["fuel"] == "geothermal"].groupby(["station", "date"])["mwh"].sum()
    thr = rs.get("geo_outage_cf", 0.6)
    for s, g in geo.groupby("station"):
        g = g.set_index("date").sort_index()
        e = gm.get(s, pd.Series(dtype=float)).reindex(g.index).fillna(0)
        cf = (e / (g["cap"] * 24)).replace([np.inf, -np.inf], np.nan)
        norm = cf.median()
        if not np.isfinite(norm) or norm <= 0.2:
            continue
        low = (cf < thr * norm).fillna(False).to_numpy()
        for a, b in _runs(low):
            seg = cf.iloc[a:b + 1]
            lost = float(((norm - seg) * g["cap"].iloc[a:b + 1] * 24).sum())
            out["geothermal"].append({"station": s, "start": str(seg.index[0]), "end": str(seg.index[-1]),
                                      "days": b - a + 1, "cf": round(float(seg.mean()), 3), "normal_cf": round(float(norm), 3),
                                      "lost_mwh": round(lost)})
    out["geothermal"].sort(key=lambda x: -x["lost_mwh"])
    return out
