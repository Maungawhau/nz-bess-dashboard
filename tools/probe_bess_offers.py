"""Show how the batteries appear in EMI Offers, Bids and interval-level ClearedOffers (debug aid)."""
import sys
from datetime import date
import pandas as pd
sys.path.insert(0, ".")
from pipeline import emi
emi.DATASETS["bids"] = ("BidsAndOffers/Bids", "_Bids.csv")
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
D = date(2026, 12, 10)
POCS = {"BRB0331", "GLN0332", "HLY0331", "HLY2201"}
UNITS = {"RUK0", "RUK99", "GLB0", "GLB99", "RHO0", "RHO99", "HLY11", "HLY91"}

def bess_rows(key):
    p = emi.find_file(key, D)
    print(f"\n######## {key}: {p}")
    if not p:
        return pd.DataFrame()
    emi.read_csv(p, nrows=1)  # download
    import os
    local = os.path.join(emi.CACHE_DIR, p)
    parts = []
    for ch in pd.read_csv(local, chunksize=500_000, low_memory=False):
        if not len(parts):
            print("columns:", list(ch.columns))
        poc = [c for c in ch.columns if "PointOfConnection" in c][0]
        parts.append(ch[ch[poc].isin(POCS)])
    df = pd.concat(parts)
    ucol = [c for c in df.columns if c.startswith("Unit")]
    if ucol:
        df = df[df[ucol[0]].isin(UNITS) | df[ucol[0]].isna()]
    print("rows for battery POCs/units:", len(df))
    return df

off = bess_rows("offers")
if len(off):
    grp = [c for c in ["Unit", "ProductType", "ProductClass", "ReserveType", "IsLatestYesNo"] if c in off]
    print(off.groupby(grp).size().to_string())
    for u in ["RUK0", "RUK99", "GLB0"]:
        x = off[(off["Unit"] == u) & (off["TradingPeriod"] == 37) & (off["IsLatestYesNo"] == "Y")]
        print(f"\n-- latest offers {u} TP37\n", x.drop(columns=[c for c in x.columns if c.startswith("UTC")], errors="ignore").to_string()[:3000])

bids = bess_rows("bids")
if len(bids):
    print(bids.head(3).T.to_string())
    grp = [c for c in bids.columns if c in ("Unit", "PointOfConnection", "ParticipantCode", "ProductClass", "IsLatestYesNo", "BidType", "IsDispatchable")]
    print(bids.groupby(grp).size().to_string()[:2000])
    tpc = [c for c in bids.columns if "TradingPeriod" in c][0]
    print(bids[bids[tpc] == 37].to_string()[:3000])

co = emi.read_csv(emi.find_file("cleared_offers", D))
co = co[co["UnitCode"].isin(UNITS)]
x = co[co["TradingPeriodNumber"] == 37].sort_values(["UnitCode", "IntervalDateTime"])
print("\n######## cleared offers TP37 battery units\n", x.to_string()[:4000])
print("intervals per TP (market):", emi.read_csv(emi.find_file("cleared_offers", D)).groupby("TradingPeriodNumber")["IntervalDateTime"].nunique().describe().to_string())
