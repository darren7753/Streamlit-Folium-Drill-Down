"""Demo: Indonesia, province -> city -> district, with dummy customer data.

Run with:  uv run streamlit run app.py
"""

from pathlib import Path

import geopandas as gpd
import pandas as pd
import streamlit as st

from folium_drilldown import DrillLevel, build_levels, drilldown_map

DATA = Path(__file__).parent / "data"
KEYS = ["WADMPR", "WADMKK", "WADMKC"]  # province, city, district
GROWTH = "CUSTOMER_GROWTH"
GROWTH_LABEL = "Customer growth 2019→2024 (%)"

st.set_page_config(page_title="Folium drill-down demo", page_icon=":material/map:", layout="wide")


@st.cache_data
def load_levels() -> list[gpd.GeoDataFrame]:
    shapes = gpd.read_file(DATA / "districts.topo.json").set_crs(4326, allow_override=True)
    shapes[KEYS] = shapes[KEYS].apply(lambda s: s.str.strip().str.upper())
    # Provinces and cities are dissolved from the districts, so their
    # outlines match exactly. 0.001 degrees is roughly 100 m.
    levels = build_levels(shapes[[*KEYS, "geometry"]], KEYS, simplify_tolerance=0.001)

    customers = pd.read_csv(DATA / "customers_dummy.csv")
    out = []
    for depth, level in enumerate(levels, start=1):
        keys = KEYS[:depth]
        stats = customers.groupby(keys)[["2019_CUST_NO", "2024_CUST_NO"]].sum().reset_index()
        stats[GROWTH] = ((stats["2024_CUST_NO"] / stats["2019_CUST_NO"] - 1) * 100).round(2)
        out.append(level.merge(stats, on=keys, how="left"))
    return out


provinces, cities, districts = load_levels()


def compact(n: float) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n:,.0f}"


st.title("Smooth drill-down maps with streamlit-folium")
st.caption(
    "Click a province to drill into its cities, then into districts. Grey regions "
    "stay clickable, and the breadcrumbs take you back up. The map is never reloaded. "
    "All numbers are randomly generated dummy data."
)

map_col, side_col = st.columns([2.2, 1], gap="large")

with map_col:
    result = drilldown_map(
        [
            DrillLevel("Province", provinces, key="WADMPR"),
            DrillLevel("City", cities, key="WADMKK"),
            DrillLevel("District", districts, key="WADMKC"),
        ],
        value_column=GROWTH,
        value_label=GROWTH_LABEL,
        root_label="Indonesia",
        key="indonesia",
    )

with side_col:
    st.subheader(" › ".join(result.path) or "Indonesia")
    view = result.data
    c19, c24 = view["2019_CUST_NO"].sum(), view["2024_CUST_NO"].sum()
    c1, c2 = st.columns(2)
    c1.metric("Customers 2019", compact(c19))
    c2.metric("Customers 2024", compact(c24), f"{(c24 / c19 - 1) * 100:+.1f}%" if c19 else None)
    if result.clicked_leaf:
        st.info(f"Selected district: **{result.clicked_leaf}**", icon=":material/location_on:")

    level_key = result.level.key
    table = (
        view[[level_key, GROWTH]]
        .rename(columns={level_key: result.level.name, GROWTH: GROWTH_LABEL})
        .sort_values(GROWTH_LABEL, ascending=False)
    )
    st.dataframe(
        table,
        hide_index=True,
        height=420,
        width="stretch",
        column_config={GROWTH_LABEL: st.column_config.NumberColumn(format="localized", width="small")},
    )
