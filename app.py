"""Demo: Indonesia, province -> city -> district, with dummy customer data.

Run with:  uv run streamlit run app.py
"""

from pathlib import Path

import altair as alt
import geopandas as gpd
import pandas as pd
import streamlit as st

from folium_drilldown import DrillLevel, build_levels, drilldown_map, reset_drilldown

DATA = Path(__file__).parent / "data"
REPO = "https://github.com/darren7753/Streamlit-Folium-Drill-Down"
KEYS = ["WADMPR", "WADMKK", "WADMKC"]  # province, city, district
C19, C24 = "2019_CUST_NO", "2024_CUST_NO"
GROWTH, NET_NEW = "CUSTOMER_GROWTH", "NET_NEW"
MAP_KEY = "indonesia"
PLURAL = {"Province": "provinces", "City": "cities", "District": "districts"}
TEAL, ORANGE = "#00806a", "#c2410c"
MAP_COLORS = ("#dcefeb", "#4da69c", "#0b4a45")  # one hue, light to dark

st.set_page_config(page_title="Folium drill-down demo", page_icon=":material/map:", layout="wide")


# ---- data -------------------------------------------------------------------


def prettify(names: pd.Series) -> pd.Series:
    """JAWA BARAT -> Jawa Barat, but keep DKI and Roman numerals in capitals."""
    return (
        names.str.strip()
        .str.title()
        .str.replace(r"\b(?:Dki|[IVX][ivx]+)\b", lambda m: m.group().upper(), regex=True)
    )


@st.cache_data(show_spinner="Building the map layers…")
def load_levels() -> list[gpd.GeoDataFrame]:
    shapes = gpd.read_file(DATA / "districts.topo.json").set_crs(4326, allow_override=True)
    customers = pd.read_csv(DATA / "customers_dummy.csv")
    shapes[KEYS] = shapes[KEYS].apply(prettify)
    customers[KEYS] = customers[KEYS].apply(prettify)
    # A few boundary strips have no city or district name: nothing to drill into.
    shapes = shapes[shapes[KEYS].fillna("").ne("").all(axis=1)]
    # Provinces and cities are dissolved from the districts, so their
    # outlines match exactly. 0.001 degrees is roughly 100 m.
    levels = build_levels(shapes[[*KEYS, "geometry"]], KEYS, simplify_tolerance=0.001)

    out = []
    for depth, level in enumerate(levels, start=1):
        keys = KEYS[:depth]
        stats = customers.groupby(keys)[[C19, C24]].sum().reset_index()
        stats[NET_NEW] = stats[C24] - stats[C19]
        stats[GROWTH] = ((stats[C24] / stats[C19] - 1) * 100).round(2)
        out.append(level.merge(stats, on=keys, how="left"))
    return out


def compact(n: float, sign: str = "") -> str:
    return f"{n / 1e6:{sign}.2f}M" if abs(n) >= 1e6 else f"{n:{sign},.0f}"


def card_header(title: str, caption: str) -> None:
    with st.container(gap=None):
        st.markdown(f"**{title}**")
        st.caption(caption)


# ---- page skeleton ----------------------------------------------------------
# The header and the metrics sit above the map but depend on what is selected
# in it, so reserve their place first and fill them in afterwards.

provinces, cities, districts = load_levels()

header = st.container(horizontal=True, vertical_alignment="center")
metrics = st.container()
map_col, rank_col = st.columns([2, 1])

with map_col, st.container(border=True, height="stretch"):
    card_header("Customer growth by region", "Click a region to drill in. Click a grey neighbour to jump sideways.")
    result = drilldown_map(
        [
            DrillLevel("Province", provinces, key="WADMPR"),
            DrillLevel("City", cities, key="WADMKK"),
            DrillLevel("District", districts, key="WADMKC"),
        ],
        value_column=GROWTH,
        value_label="Customer growth 2019→2024 (%)",
        colors=MAP_COLORS,
        root_label="Indonesia",
        legend_format="{:+,.0f}%",
        height=460,
        key=MAP_KEY,
    )

level, level_key = result.level.name, result.level.key
view = result.data.drop(columns="geometry").dropna(subset=[GROWTH])
view = view.sort_values(GROWTH, ascending=False).reset_index(drop=True)
place = result.path[-1] if result.path else "Indonesia"

# ---- header -----------------------------------------------------------------

with header:
    with st.container(gap=None):
        st.title(f":material/map: {place}", anchor=False)
        parents = " · ".join(["Indonesia", *result.path[:-1]]) + " · " if result.path else ""
        st.caption(f"{parents}{len(view)} {PLURAL[level]} · 2019 to 2024 · randomly generated dummy data")
    with st.container(horizontal=True, width="content"):
        st.button(
            "Reset",
            icon=":material/restart_alt:",
            type="tertiary",
            disabled=not result.path,
            on_click=reset_drilldown,
            args=(MAP_KEY,),
        )
        st.download_button(
            "Export",
            view.to_csv(index=False),
            file_name=f"{place.lower().replace(' ', '-').replace('/', '-')}.csv",
            mime="text/csv",
            icon=":material/download:",
            on_click="ignore",
        )
        st.link_button("Source", REPO, icon=":material/code:")

# ---- metrics ----------------------------------------------------------------

c19, c24 = view[C19].sum(), view[C24].sum()
best = view.iloc[0]
growing = int((view[GROWTH] > 0).sum())

with metrics:
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "Customers",
        compact(c24),
        f"{(c24 / c19 - 1) * 100:+.1f}%",
        delta_description="vs. 2019",
        icon=":material/group:",
        border=True,
    )
    m2.metric(
        "Net new customers",
        compact(c24 - c19, "+"),
        f"from {compact(c19)} in 2019",
        delta_color="off",
        delta_arrow="off",
        icon=":material/person_add:",
        border=True,
    )
    m3.metric(
        f"Fastest-growing {level.lower()}",
        best[level_key],
        f"{best[GROWTH]:+.1f}%",
        icon=":material/trending_up:",
        border=True,
    )
    m4.metric(
        f"{PLURAL[level].capitalize()} growing",
        f"{growing} of {len(view)}",
        f"{growing / len(view):.0%}",
        delta_color="off",
        delta_arrow="off",
        icon=":material/public:",
        border=True,
    )

# ---- ranking: clicking a row drills in, just like clicking the map -----------

table_key = "ranking-" + "/".join(result.path)  # a new key clears the selection


def drill_from_table() -> None:
    rows = st.session_state[table_key].selection.rows
    if rows:
        reset_drilldown(MAP_KEY, [*result.path, view[level_key].iloc[rows[0]]])


can_drill = level != "District"
with rank_col, st.container(border=True, height="stretch"):
    if can_drill:
        hint = "Select a row to drill into it."
    elif result.clicked_leaf:
        leaf = view[view[level_key] == result.clicked_leaf].iloc[0]
        hint = (
            f":material/location_on: **{result.clicked_leaf}**: {leaf[C19]:,.0f} → "
            f"{leaf[C24]:,.0f} customers ({leaf[GROWTH]:+.1f}%)"
        )
    else:
        hint = "Click a district on the map to highlight it."
    card_header(f"{PLURAL[level].capitalize()} ranked by growth", hint)
    st.dataframe(
        view[[level_key, C24, GROWTH]],
        key=table_key,
        hide_index=True,
        height="stretch",
        column_config={
            level_key: st.column_config.TextColumn(level, width=170),
            C24: st.column_config.NumberColumn("Customers", format="compact", width=80),
            GROWTH: st.column_config.NumberColumn("Growth", format="%+.1f%%", width=70),
        },
        on_select=drill_from_table if can_drill else "ignore",
        selection_mode="single-row",
    )

# ---- where the change comes from --------------------------------------------

with st.container(border=True):
    top = view.loc[view[NET_NEW].abs().sort_values(ascending=False).index[:10]]
    card_header(
        "Where the change comes from",
        f"Net new customers, 2019 to 2024, in the {len(top)} {PLURAL[level]} that moved most"
        if len(top) > 1
        else "Net new customers, 2019 to 2024",
    )
    base = alt.Chart(top).encode(
        y=alt.Y(f"{level_key}:N", sort=top[level_key].tolist(), title=None, axis=alt.Axis(labelLimit=220)),
        x=alt.X(f"{NET_NEW}:Q", title=None, axis=alt.Axis(format="~s", tickCount=6)),
        tooltip=[
            alt.Tooltip(f"{level_key}:N", title=level),
            alt.Tooltip(f"{NET_NEW}:Q", title="Net new customers", format="+,"),
            alt.Tooltip(f"{C19}:Q", title="Customers 2019", format=","),
            alt.Tooltip(f"{C24}:Q", title="Customers 2024", format=","),
        ],
    )
    bars = base.mark_bar(size=16, cornerRadiusEnd=4).encode(
        color=alt.condition(alt.datum[NET_NEW] >= 0, alt.value(TEAL), alt.value(ORANGE))
    )
    st.altair_chart(bars.properties(height=alt.Step(28)))
