"""Add wind/solar/geothermal/hydro/thermal plant to the synthetic EMI files (run after make_synthetic.py).

    python tests/make_synthetic.py tests/fixtures 2026-01-01 2026-03-15
    python tests/make_synthetic_ren.py tests/fixtures 2026-01-01 2026-03-15
"""
import glob
import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

R = "Datasets/Wholesale"
rng = np.random.default_rng(11)

# name, poc, unit, fuel code, tech, island, MW, commissioned
PLANT = [
    ("Harapaki", "HRP2201", "HRP0", "WIN", "ONW", "NI", 176, "2024-06-01"),
    ("Turitea Wind Farm", "LTN2201", "TUR0", "WIN", "ONW", "NI", 222, "2023-01-01"),
    ("Te Uku", "TUK0331", "TUK0", "WIN", "ONW", "NI", 64, "2011-01-01"),
    ("White Hill", "NMA0331", "WHL0", "WIN", "ONW", "SI", 58, "2007-01-01"),
    ("Kaiwera Downs Wind Farm", "GOR0331", "KWD0", "WIN", "ONW", "SI", 43, "2023-01-01"),
    ("Kōwhai Park Solar Farm", "ISL0661", "KPS0", "SOL", "PV", "SI", 150, "2025-11-01"),
    ("Lauriston Solar Farm", "ASB0661", "LAU0", "SOL", "PV", "SI", 47, "2025-01-01"),
    ("Taiohi Solar Farm", "HLY0331", "TOH0", "SOL", "PV", "NI", 30, "2025-01-01"),
    ("Tauhei Solar Farm", "TAU0331", "THS0", "SOL", "PV", "NI", 150, "2026-02-14"),
    ("Te Mihi 1", "THI2201", "THI0", "GEO", "GEO", "NI", 166, "2014-01-01"),
    ("Ngā Tamariki", "NAP2201", "NTM0", "GEO", "GEO", "NI", 86, "2013-01-01"),
    ("Mokai", "WKM2201", "MOK0", "GEO", "GEO", "NI", 112, "2000-01-01"),
    ("Arapuni", "ARI1101", "ARI0", "HYD", "HYD", "NI", 196, "1929-01-01"),
    ("Arapuni", "ARI1102", "ARI0", "HYD", "HYD", "NI", 196, "1929-01-01"),
    ("Tokaanu", "TKU2201", "TKU0", "HYD", "HYD", "NI", 240, "1973-01-01"),
    ("Clyde", "CYD2201", "CYD0", "HYD", "HYD", "SI", 432, "1992-01-01"),
    ("Manapōuri", "MAN2201", "MAN0", "HYD", "HYD", "SI", 850, "1971-01-01"),
    ("Huntly 5", "HLY2201", "HLY5X", "GAS", "CCGT", "NI", 400, "2007-01-01"),
    ("Junction Road", "JRD1101", "JRD0", "GAS", "OCGT", "NI", 100, "2020-01-01"),
]


def ts(d, tp):
    return (pd.Timestamp(d).tz_localize("Pacific/Auckland") + pd.Timedelta(minutes=30 * (tp - 1))).isoformat()


def main(base, a, b):
    fleet = [[n, p, u, "GG", t, t, f, f, "N", "X", "Operator", c, None, mw, "2020-01-01", "2099-12-31"]
             for n, p, u, f, t, isl, mw, c in PLANT]
    for n, p, u, t, mw in (("Ruakākā Energy Park BESS", "BRB0331", "RUK0", "BAT", 100),
                           ("Glenbrook-Ohurua Battery", "GLN0332", "GLB0", "BAT", 100),
                           ("Glenbrook Steel", "GLN0332", "GLN0", "COG", 26)):
        fleet.append([n, p, u, "GG", t, t, "ELE" if t == "BAT" else "GAS", "", "N", "X", "Op", "2020-01-01", None, mw, "2020-01-01", "2099-12-31"])
    cols = ["PlantName", "PointOfConnectionCode", "UnitCode", "ReconciliationTypeCode", "TechnologyCode", "Technology", "FuelCode",
            "Fuel", "PeakingPlantFlag", "PlantOperatorCode", "PlantOperator", "DateCommissioned", "DateDecommissioned",
            "NameplateMegawatts", "EffectiveStartDate", "EffectiveEndDate"]
    for f in glob.glob(f"{base}/{R}/Generation/GenerationFleet/Existing/*.csv"):
        os.remove(f)
    pd.DataFrame(fleet, columns=cols).to_csv(f"{base}/{R}/Generation/GenerationFleet/Existing/DispatchedGenerationPlant.csv", index=False)

    w_ni, w_si = 0.4, 0.4
    d = a
    while d <= b:
        s, y = d.strftime("%Y%m%d"), d.year
        co_p = f"{base}/{R}/DispatchAndPricing/ClearedOffers/{y}/{s}_ClearedOffers.csv"
        of_p = f"{base}/{R}/BidsAndOffers/Offers/{y}/{s}_Offers.csv"
        ep_p = f"{base}/{R}/DispatchAndPricing/FinalEnergyPrices/{s}_FinalEnergyPrices.csv"
        co, of, ep = pd.read_csv(co_p), pd.read_csv(of_p), pd.read_csv(ep_p)
        of["ForecastOfGenerationPotentialMegawatts"] = np.nan
        cloud = rng.uniform(0.25, 1.0)
        add_co, add_of, add_ep = [], [], []
        price = ep[ep["PointOfConnection"] == "OTA2201"].set_index("TradingPeriod")["DollarsPerMegawattHour"]
        for tp in range(1, 49):
            h = (tp - 0.5) / 2
            w_ni = float(np.clip(0.93 * w_ni + 0.07 * 0.38 + 0.06 * rng.standard_normal(), 0, 1))
            w_si = float(np.clip(0.93 * w_si + 0.07 * 0.35 + 0.05 * rng.standard_normal() + 0.02 * (w_ni - 0.4), 0, 1))
            sun = max(0.0, np.sin(np.pi * (h - 6) / 14)) ** 1.4 * cloud
            p = float(price.get(tp, 100))
            for n, poc, u, f, t, isl, mw, c in PLANT:
                if pd.Timestamp(c).date() > d:
                    continue
                if f == "WIN":
                    pot = mw * float(np.clip((w_ni if isl == "NI" else w_si) + 0.08 * rng.standard_normal(), 0, 0.97))
                elif f == "SOL":
                    pot = mw * float(np.clip(sun * rng.uniform(0.9, 1.05), 0, 0.95))
                elif f == "GEO":
                    outage = n == "Ngā Tamariki" and date(2026, 2, 3) <= d <= date(2026, 2, 9)
                    pot = mw * (0.35 if outage else 0.93) * rng.uniform(0.98, 1.0)
                elif f == "HYD":
                    share = mw / 1914.0
                    pot = mw * float(np.clip(0.55 + 0.35 * np.exp(-((h - 18.5) / 2.5) ** 2) - 0.6 * share * (w_ni + w_si - 0.8)
                                             - 0.25 * sun, 0.1, 0.98))
                    pot = pot / (2 if n == "Arapuni" else 1)
                else:
                    pot = mw * float(np.clip(0.8 - 0.9 * (w_ni + w_si) / 2 - 0.3 * sun, 0, 0.95)) if t == "CCGT" else (60 if p > 300 else 0)
                cleared = pot * (0.6 if f in ("WIN", "SOL") and p < 5 else 1.0)          # curtailed at very low prices
                if cleared > 0.05:
                    add_co.append([d.isoformat(), tp, ts(d, tp), "Injection", poc, u, "North Island" if isl == "NI" else "South Island",
                                   "X", round(cleared, 2), None, None])
                if f not in ("WIN", "SOL"):
                    px = {"GEO": (0.01, 0.01), "HYD": (40, 160), "GAS": (180, 320)}[f]
                    for k, (share, pp) in enumerate(((0.6, px[0]), (0.4, px[1]))):
                        add_of.append([d.isoformat(), tp, poc, u, "X", "Energy", "Injection", "", k + 1, round(mw * share / (2 if n == "Arapuni" else 1), 2), pp, "Y", None])
                if f in ("WIN", "SOL"):
                    add_of.append([d.isoformat(), tp, poc, u, "X", "Energy", "Injection", "", 1, round(pot, 2), 0.01, "Y", round(pot, 2)])
                    add_of.append([d.isoformat(), tp, poc, u, "X", "Energy", "Injection", "", 1, round(pot, 2), 0.01, "N", round(pot * 0.9, 2)])
            for poc, k in (("HRP2201", 1.02), ("LTN2201", 0.98), ("ISL0661", 0.88), ("ASB0661", 0.9), ("THI2201", 1.0), ("CYD2201", 0.86)):
                add_ep.append([d.isoformat(), tp, poc, round(p * k, 2)])
        # nodal volumes with islands: generation from the plant above, load so the NI imports ~600 MW by day,
        # with a few half-hours of southward flow
        nv_p = f"{base}/{R}/DispatchAndPricing/NodalPricesAndVolumes/{y}/{s}_DispatchNodalPricesAndVolumes.csv"
        nv = pd.read_csv(nv_p); nv["Island"] = "North Island"
        gen = pd.DataFrame(add_co, columns=co.columns)
        add_nv = []
        for tp in range(1, 49):
            g = gen[gen["TradingPeriodNumber"] == tp] if "TradingPeriodNumber" in gen else gen[gen.iloc[:, 1] == tp]
            gi = g.groupby(g.iloc[:, 6])[g.columns[8]].sum()
            ni_g, si_g = float(gi.get("North Island", 0)), float(gi.get("South Island", 0))
            flow = 600 * np.sin(np.pi * tp / 48) - (250 if tp in (24, 25, 26) else 0)
            ts_ = ts(d, tp)
            add_nv.append([d.isoformat(), tp, ts_, "NIG0001", "", 0.0, ni_g, 100.0, "North Island"])
            add_nv.append([d.isoformat(), tp, ts_, "SIG0001", "", 0.0, si_g, 90.0, "South Island"])
            add_nv.append([d.isoformat(), tp, ts_, "NIL0001", "", ni_g + flow, 0.0, 100.0, "North Island"])
            add_nv.append([d.isoformat(), tp, ts_, "SIL0001", "", max(si_g - flow * 1.03, 0), 0.0, 90.0, "South Island"])
        nv = pd.concat([nv, pd.DataFrame(add_nv, columns=nv.columns)], ignore_index=True)
        nv.to_csv(nv_p, index=False)
        co = pd.concat([co, pd.DataFrame(add_co, columns=co.columns)], ignore_index=True)
        of = pd.concat([of, pd.DataFrame(add_of, columns=of.columns)], ignore_index=True)
        ep = pd.concat([ep, pd.DataFrame(add_ep, columns=ep.columns)], ignore_index=True)
        co.to_csv(co_p, index=False)
        of.to_csv(of_p, index=False)
        ep.to_csv(ep_p, index=False)
        d += timedelta(days=1)
    print("ok")


if __name__ == "__main__":
    main(sys.argv[1], date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3]))
