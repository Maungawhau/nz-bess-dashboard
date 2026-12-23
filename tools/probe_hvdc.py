import sys
import pandas as pd
sys.path.insert(0, ".")
from pipeline import emi, bess as B
from datetime import date
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
n = emi.list_blobs("Datasets/Wholesale/Metered_data/HVDC_Flows/")
print("## files", len(n)); print("\n".join(n[:5])); print("\n".join(n[-12:]))
csv = [x for x in n if x.lower().endswith(".csv")]
t = emi.read_csv(csv[-1]); print("\n## latest", csv[-1], len(t), list(t.columns)); print(t.head(8).to_string()); print(t.tail(4).to_string())
for c in t.columns:
    if t[c].nunique() < 12: print(c, t[c].unique())
# compare with island net from nodal volumes for one day
d = date(2026, 11, 10)
raw = emi.read_csv(emi.find_file("nodal_volumes", d))
raw["Island"] = raw["Island"].astype(str).str[0]
g = raw.groupby(["TradingPeriodNumber", "Island"])[["GenerationMegawatts", "LoadMegawatts"]].sum().unstack()
nint = raw.groupby("TradingPeriodNumber")["IntervalDateTime"].nunique()
net_si = (g[("GenerationMegawatts", "S")] - g[("LoadMegawatts", "S")]) / nint
net_ni = (g[("GenerationMegawatts", "N")] - g[("LoadMegawatts", "N")]) / nint
print("\n## island net (gen - load), MW, 10 Nov"); print(pd.DataFrame({"si_net": net_si, "ni_net": net_ni}).round(0).T.to_string())
