"""Generate the dummy dataset shipped with the demo (data/customers_dummy.csv).

Every number is random. The file has one row per district with a customer
count for two snapshot years, keyed by district (WADMKC), city (WADMKK) and
province (WADMPR).

    uv run scripts/make_dummy_data.py
"""

from pathlib import Path

import geopandas as gpd
import numpy as np

DATA = Path(__file__).resolve().parents[1] / "data"
rng = np.random.default_rng(244)

districts = gpd.read_file(DATA / "districts.topo.json")
df = (
    districts[["WADMKC", "WADMKK", "WADMPR"]]
    .apply(lambda s: s.str.strip().str.upper())
    .replace("", np.nan)
    .dropna()
    .drop_duplicates()
    .sort_values(["WADMPR", "WADMKK", "WADMKC"])
    .reset_index(drop=True)
)

# Regional "attractiveness" so neighbouring districts look related.
province_factor = df["WADMPR"].map({p: rng.lognormal(0, 0.8) for p in df["WADMPR"].unique()})
city_factor = df["WADMKK"].map({c: rng.lognormal(0, 0.5) for c in df["WADMKK"].unique()})
base = rng.lognormal(5.5, 1.0, len(df)) * province_factor * city_factor
growth = rng.normal(0.25, 0.35, len(df)) + (province_factor - 1) * 0.1

df["2019_CUST_NO"] = np.maximum(1, np.round(base)).astype(int)
df["2024_CUST_NO"] = np.maximum(1, np.round(df["2019_CUST_NO"] * (1 + growth))).astype(int)

df.to_csv(DATA / "customers_dummy.csv", index=False)
print(f"wrote {len(df)} rows -> {DATA / 'customers_dummy.csv'}")
