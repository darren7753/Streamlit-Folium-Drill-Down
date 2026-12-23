# Smooth drill-down maps with streamlit-folium <a href="https://folium-drill-down.streamlit.app/" target="_blank"><img src="https://static.streamlit.io/badges/streamlit_badge_black_white.svg" alt="Open in Streamlit"></a>

Click a region to zoom into it and see its children. Click again to go deeper, and use the breadcrumbs to go back up. The map never reloads or flickers, and panning or zooming never reruns your app.

![Drill-down demo: Indonesia → province → city → district](docs/demo-2739fa2b.gif)

This repo is my answer to [streamlit-folium#244: *Can Streamlit Folium support smooth drill-down functionality?*](https://github.com/randyzwitch/streamlit-folium/issues/244). It started as an app hard-coded to my own map. It is now a small, reusable module that works with **any** hierarchy of polygons: country → state → county, region → store area, continent → country, and so on.

## The problem

The naive approach rebuilds the `folium.Map` with the new layers every time the user clicks. `st_folium` then sees a different map and re-mounts the whole component. The map goes blank, the tiles reload, and the view jumps. On top of that, every pan and zoom reruns the script by default.

## The trick

`st_folium` treats its two inputs differently:

| Input | What happens when it changes |
| --- | --- |
| the `folium.Map` itself | the component re-mounts (map reloads) |
| `feature_group_to_add` | the layer is swapped **in place** on the existing Leaflet map |

So `folium_drilldown.py`:

1. **Keeps the base map identical on every rerun.** It holds only the top level, coloured by your metric.
2. **Puts everything that depends on the selection into `feature_group_to_add`.** That's the coloured children of the clicked region, the greyed-out siblings and ancestors (still clickable, so you can jump sideways), and a tiny script that calls Leaflet's `flyToBounds` for the smooth zoom animation.
3. **Reruns only when a shape is clicked.** It does this with `returned_objects=["last_object_clicked_count", "last_active_drawing"]` and an `on_change` callback. Every GeoJSON feature carries its level and its path, so the callback knows exactly what was clicked.

## Use it in your project

Copy [`folium_drilldown.py`](folium_drilldown.py) into your project. It's one file with no extra dependencies beyond `streamlit`, `streamlit-folium`, `folium` and `geopandas`. Then:

```python
import geopandas as gpd
import streamlit as st
from folium_drilldown import DrillLevel, drilldown_map

# One GeoDataFrame per level. Each one has its own key column AND the key
# columns of every level above it, plus the value you want to colour by.
states   = gpd.read_file("states.geojson")    # columns: state, sales, geometry
counties = gpd.read_file("counties.geojson")  # columns: state, county, sales, geometry

result = drilldown_map(
    [
        DrillLevel("State", states, key="state"),
        DrillLevel("County", counties, key="county"),
    ],
    value_column="sales",
    root_label="USA",
)

st.write("You are looking at:", result.selection)   # e.g. {"State": "Texas"}
st.dataframe(result.data.drop(columns="geometry"))  # the regions on screen
```

Any number of levels works. Each click goes one level deeper, and a click on the deepest level selects that region (outlined on the map) without moving the camera.

### Boundaries that don't line up? Use `build_levels`

Boundary files for different levels usually come from different sources, so a province outline rarely matches the union of its cities. When you drill in, the parent then sticks out from under its children. That leaves slivers you can even hover.

`build_levels` fixes this. It takes only the **finest** level and dissolves it into all the levels above, so the outlines match exactly at every level. It can also simplify the shapes. Neighbouring regions are simplified together (`shapely.coverage_simplify`), so no gaps open up between them.

```python
from folium_drilldown import build_levels

districts = gpd.read_file("districts.geojson")  # columns: province, city, district, customers, geometry
provinces, cities, districts = build_levels(
    districts, ["province", "city", "district"], simplify_tolerance=0.001
)
```

Numeric columns are summed by default (`aggfunc=`). Recompute ratios such as growth rates from the summed totals afterwards; see [`app.py`](app.py).

### API

**`build_levels(gdf, keys, *, aggfunc="sum", simplify_tolerance=None)`** builds every level from the finest one (see above).

**`DrillLevel(name, data, key, value_column=None, tooltip_fields=None, tooltip_aliases=None)`** describes one level of the hierarchy.

**`drilldown_map(levels, value_column, *, ...)`** renders the map and returns a `DrillDownResult`. Useful keyword arguments:

| Argument | Default | Notes |
| --- | --- | --- |
| `key` | `"drilldown"` | Use a different key for each map on a page. |
| `value_label` | column name | Label for tooltips and the legend. |
| `colors` | yellow → blue | Linear colour scale. It is rescaled to the regions on screen, so every level has contrast. |
| `border_color` | grey | Outline of the coloured regions. |
| `tiles` | `"Esri.WorldGrayCanvas"` | Any folium tile name. |
| `height`, `padding`, `max_zoom`, `fly_duration` | `520`, `20`, `13`, `0.6` | Map size and camera behaviour. |
| `root_label`, `show_breadcrumbs`, `show_legend`, `legend_format` | | UI around the map. |
| `coordinate_precision` | `5` | Decimals sent to the browser (about 1 m). Shrinks the payload a lot, and shared edges stay shared. |
| `map_kwargs` | `None` | Extra `folium.Map` arguments. They must not depend on the selection, or the map will reload. |

**`DrillDownResult`** has `path`, `selection`, `level`, `data` (the coloured regions as a GeoDataFrame), `clicked_leaf` and `depth`. Use it to drive tables, charts and metrics next to the map.

**`reset_drilldown(key, path=())`** jumps to a path programmatically, for example from a "Reset" button or a selectbox.

### Tips

- **Keep the top level light.** It is part of the base map, so it is sent on every rerun. Use `simplify_tolerance`, and lower `coordinate_precision` for big countries.
- **Cache the loading** with `@st.cache_data`. `build_levels` on about 7,000 districts takes a few seconds.
- Changing `value_column` recolours the base map, so the map reloads once. That's expected. Clicks never reload it.

## Run the demo

The demo drills through Indonesia: province → city → district, coloured by customer growth. The metrics, ranking and chart follow the map through `DrillDownResult`, and selecting a row in the ranking drills in through `reset_drilldown`. Provinces and cities are built from the district boundaries with `build_levels`. All customer numbers in `data/customers_dummy.csv` are **randomly generated** by [`scripts/make_dummy_data.py`](scripts/make_dummy_data.py).

```bash
uv sync
uv run streamlit run app.py
```

Or with pip: `pip install -r requirements.txt && streamlit run app.py`.

Boundaries: Indonesian district boundaries (2024) from LapakGIS, converted to TopoJSON.

Tested with Python 3.12, Streamlit 1.68, streamlit-folium 0.28 and folium 1.0.

## License

The code is released under the [MIT License](LICENSE), © Mathew Darren Kusuma. It covers the code only, not the boundary data from LapakGIS, which belong to their owners and keep their own terms.
