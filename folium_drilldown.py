"""Smooth, multi-level drill-down choropleth maps for Streamlit + streamlit-folium.

Drop this single file into your project and call :func:`drilldown_map`.

Why it is smooth
----------------
``st_folium`` re-mounts (and visibly reloads) the whole map whenever the
``folium.Map`` you pass changes. It does *not* re-mount when only the
``feature_group_to_add`` argument changes: that layer is swapped in place on
the existing Leaflet map. So this module:

1. builds a base map that is identical on every rerun (top level only),
2. puts everything that depends on the current selection (the children of the
   clicked region, the greyed-out context, and a small "fly to bounds"
   script) into ``feature_group_to_add``,
3. asks ``st_folium`` to rerun the app only when a shape is clicked
   (``returned_objects=["last_object_clicked_count", "last_active_drawing"]``),
   so panning and zooming never trigger a rerun.

See https://github.com/randyzwitch/streamlit-folium/issues/244 for the
background.
"""

from __future__ import annotations

import html
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import branca
import folium
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
import streamlit as st
from branca.element import Element, MacroElement
from jinja2 import Template
from streamlit_folium import st_folium

__all__ = ["DrillLevel", "DrillDownResult", "build_levels", "drilldown_map", "reset_drilldown"]

_LEVEL_PROP = "_dd_level"
_PATH_PROP = "_dd_path"


@dataclass
class DrillLevel:
    """One level of the hierarchy (e.g. country -> province -> city).

    Parameters
    ----------
    name:
        Human-readable name of the level, used in breadcrumbs and tooltips.
    data:
        GeoDataFrame with one row per region of this level. It must contain
        the ``key`` column of this level **and of every level above it**, so
        that each region knows its parents (e.g. the city level has both a
        province column and a city column).
    key:
        Column that identifies a region within its parent.
    value_column:
        Column used to colour the regions. Defaults to the ``value_column``
        given to :func:`drilldown_map`.
    tooltip_fields / tooltip_aliases:
        Columns (and their labels) shown on hover. Defaults to the keys of
        this level and its ancestors plus the value column.
    """

    name: str
    data: gpd.GeoDataFrame
    key: str
    value_column: str | None = None
    tooltip_fields: Sequence[str] | None = None
    tooltip_aliases: Sequence[str] | None = None


@dataclass
class DrillDownResult:
    """What the user is currently looking at."""

    path: tuple[str, ...]
    """Keys of the selected regions, from the top level down."""
    selection: dict[str, str]
    """The same, as ``{level name: key}``."""
    level: DrillLevel
    """The level whose regions are currently shown in colour."""
    data: gpd.GeoDataFrame
    """The regions currently shown in colour (handy for tables and charts)."""
    clicked_leaf: str | None = None
    """Key of the clicked region on the deepest level, if any."""
    depth: int = 0
    """How many levels deep the user has drilled (0 = top level)."""


class _FlyToBounds(MacroElement):
    """Leaflet ``flyToBounds`` call, executed when the feature group changes.

    The first call on a freshly mounted map jumps without animation.
    """

    _template = Template(
        """
        {% macro script(this, kwargs) %}
        (function () {
            var map = window.map;
            if (!map) { return; }
            var bounds = {{ this.bounds | tojson }};
            var options = {{ this.options | tojson }};
            if (map.__ddFitted) {
                map.flyToBounds(bounds, options);
            } else {
                map.fitBounds(bounds, Object.assign({}, options, {animate: false}));
                map.__ddFitted = true;
            }
        })();
        {% endmacro %}
        """
    )

    def __init__(self, bounds: list[list[float]], padding: int, max_zoom: float | None, duration: float):
        super().__init__()
        self._name = "FlyToBounds"
        self.bounds = bounds
        self.options = {"padding": [padding, padding], "duration": duration}
        if max_zoom is not None:
            self.options["maxZoom"] = max_zoom


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _state_keys(key: str) -> tuple[str, str, str]:
    return f"{key}__dd_path", f"{key}__dd_leaf", f"{key}__dd_map"


def reset_drilldown(key: str = "drilldown", path: Sequence[str] = ()) -> None:
    """Jump to ``path`` (default: the top level). Safe to use as a callback."""
    path_key, leaf_key, _ = _state_keys(key)
    st.session_state[path_key] = list(path)
    st.session_state[leaf_key] = None


def _validate(levels: Sequence[DrillLevel], value_column: str | None) -> None:
    if not levels:
        raise ValueError("drilldown_map needs at least one DrillLevel.")
    keys: list[str] = []
    for lvl in levels:
        keys.append(lvl.key)
        missing = [k for k in keys if k not in lvl.data.columns]
        if missing:
            raise ValueError(
                f"Level {lvl.name!r} is missing column(s) {missing}. Every level "
                "must contain its own key and the keys of all levels above it."
            )
        col = lvl.value_column or value_column
        if col is None or col not in lvl.data.columns:
            raise ValueError(f"Level {lvl.name!r} has no value column {col!r}.")


def _filter(level_idx: int, levels: Sequence[DrillLevel], path: Sequence[str]) -> gpd.GeoDataFrame:
    """Regions of ``levels[level_idx]`` whose ancestors match ``path``."""
    df = levels[level_idx].data
    mask = pd.Series(True, index=df.index)
    for lvl, value in zip(levels[:level_idx], path):
        mask &= df[lvl.key].astype(str) == value
    return df[mask]


def _bounds(gdf: gpd.GeoDataFrame) -> list[list[float]] | None:
    if gdf.empty:
        return None
    minx, miny, maxx, maxy = gdf.total_bounds
    return [[float(miny), float(minx)], [float(maxy), float(maxx)]]


def _colormap(values: pd.Series, colors: Sequence[str], caption: str) -> branca.colormap.LinearColormap | None:
    values = pd.to_numeric(values, errors="coerce").dropna()
    if values.empty:
        return None
    vmin, vmax = float(values.min()), float(values.max())
    if vmin == vmax:
        vmax = vmin + 1
    return branca.colormap.LinearColormap(colors=list(colors), vmin=vmin, vmax=vmax, caption=caption)


def _tooltip(level_idx: int, levels: Sequence[DrillLevel], value_column: str, value_label: str) -> folium.GeoJsonTooltip:
    lvl = levels[level_idx]
    fields = list(lvl.tooltip_fields or [*(l.key for l in levels[: level_idx + 1]), value_column])
    if lvl.tooltip_aliases is not None:
        aliases = list(lvl.tooltip_aliases)
    elif lvl.tooltip_fields is None:
        aliases = [*(l.name for l in levels[: level_idx + 1]), value_label]
    else:
        aliases = fields
    return folium.GeoJsonTooltip(fields=fields, aliases=aliases, localize=True, sticky=True)


def _geojson(
    level_idx: int,
    levels: Sequence[DrillLevel],
    gdf: gpd.GeoDataFrame,
    *,
    value_column: str,
    value_label: str,
    style: Callable[[dict], dict],
    highlight: dict,
    name: str,
    precision: int | None,
) -> folium.GeoJson:
    """GeoJSON layer whose features carry their level and path for click handling."""
    ancestors = [l.key for l in levels[: level_idx + 1]]
    lvl = levels[level_idx]
    tooltip_cols = list(lvl.tooltip_fields or [])
    cols = list(dict.fromkeys([*ancestors, value_column, *tooltip_cols, gdf.geometry.name]))
    out = gdf[cols].copy()
    out[_LEVEL_PROP] = level_idx
    out[_PATH_PROP] = out[ancestors].astype(str).apply(lambda r: json.dumps(list(r)), axis=1)
    if precision is not None:
        # Fewer digits = much smaller payload. Shared vertices round to the
        # same value, so neighbouring outlines still line up.
        geom = out.geometry.name
        out[geom] = shapely.transform(out[geom].values, lambda xy: np.round(xy, precision))
    return folium.GeoJson(
        out.to_json(na="null", drop_id=True),
        name=name,
        style_function=style,
        highlight_function=lambda _: highlight,
        tooltip=_tooltip(level_idx, levels, value_column, value_label),
        zoom_on_click=False,
    )


def _choropleth_style(value_column: str, cmap, base: dict, missing_color: str) -> Callable[[dict], dict]:
    def style(feature: dict) -> dict:
        value = feature["properties"].get(value_column)
        fill = cmap(value) if cmap is not None and value is not None else missing_color
        return {**base, "fillColor": fill}

    return style


def _legend_html(cmap: branca.colormap.LinearColormap, caption: str, fmt: str) -> str:
    stops = ", ".join(cmap.rgb_hex_str(cmap.vmin + (cmap.vmax - cmap.vmin) * i / 10) for i in range(11))
    return f"""
    <div style="font-size:0.8rem;line-height:1.2;">
      <div style="margin-bottom:4px;opacity:0.8;">{html.escape(caption)}</div>
      <div style="height:10px;border-radius:5px;background:linear-gradient(to right, {stops});"></div>
      <div style="display:flex;justify-content:space-between;opacity:0.8;margin-top:2px;">
        <span>{fmt.format(cmap.vmin)}</span><span>{fmt.format(cmap.vmax)}</span>
      </div>
    </div>"""


# ---------------------------------------------------------------------------
# data preparation
# ---------------------------------------------------------------------------


def build_levels(
    gdf: gpd.GeoDataFrame,
    keys: Sequence[str],
    *,
    aggfunc: str | dict | Callable = "sum",
    simplify_tolerance: float | None = None,
) -> list[gpd.GeoDataFrame]:
    """Build every level of the hierarchy from the finest one.

    Boundary files for different levels (e.g. a provinces file and a
    districts file) rarely line up exactly, so a parent region sticks out
    from under its children when you drill in. Dissolving the finest level
    into its parents makes the outlines coincide at every level.

    Parameters
    ----------
    gdf:
        The finest level: one row per region, with one column per key in
        ``keys`` (top level first) plus any numeric data to aggregate.
    keys:
        Key columns from the top level down, e.g.
        ``["province", "city", "district"]``.
    aggfunc:
        How to aggregate the other columns when dissolving (see
        :meth:`geopandas.GeoDataFrame.dissolve`). Recompute ratios such as
        growth rates afterwards from the aggregated totals.
    simplify_tolerance:
        Optional simplification tolerance in CRS units (degrees for
        EPSG:4326; ``0.001`` is roughly 100 m). Neighbouring regions are
        simplified together, so no gaps or overlaps appear between them.

    Returns
    -------
    list of GeoDataFrame
        One per key, top level first. Level ``i`` has the columns
        ``keys[: i + 1]``, the aggregated data and ``geometry``. A row that
        is missing a key only takes part in the levels above that key.
    """
    keys = list(keys)
    gdf = gdf.copy()
    geom = shapely.make_valid(gdf.geometry.values, method="structure", keep_collapsed=False)
    if simplify_tolerance:
        geom = shapely.coverage_simplify(geom, simplify_tolerance)
    gdf[gdf.geometry.name] = geom
    gdf = gdf[~gdf.geometry.is_empty]

    data_cols = [c for c in gdf.columns if c not in keys and c != gdf.geometry.name]
    present = gdf[keys].notna() & gdf[keys].astype(str).apply(lambda s: s.str.strip() != "")
    levels = []
    for i in range(len(keys)):
        by = keys[: i + 1]
        rows = gdf[present[by].all(axis=1)]
        cols = [*by, *(c for c in data_cols if aggfunc != "sum" or pd.api.types.is_numeric_dtype(rows[c]))]
        dissolved = rows[[*cols, rows.geometry.name]].dissolve(by=by, aggfunc=aggfunc).reset_index()
        levels.append(dissolved)
    return levels


# ---------------------------------------------------------------------------
# main entry point
# ---------------------------------------------------------------------------


def drilldown_map(
    levels: Sequence[DrillLevel],
    value_column: str | None = None,
    *,
    key: str = "drilldown",
    value_label: str | None = None,
    colors: Sequence[str] = ("#ffffd9", "#41b6c4", "#081d58"),
    missing_color: str = "#d9d9d9",
    context_color: str = "#ececec",
    border_color: str = "#8a9694",
    tiles: str = "Esri.WorldGrayCanvas",
    height: int = 520,
    padding: int = 20,
    max_zoom: float | None = 13,
    fly_duration: float = 0.6,
    root_label: str = "All",
    show_breadcrumbs: bool = True,
    show_legend: bool = True,
    legend_format: str = "{:,.2f}",
    coordinate_precision: int | None = 5,
    map_kwargs: dict[str, Any] | None = None,
) -> DrillDownResult:
    """Render a choropleth map you can drill into by clicking regions.

    Click a region to zoom into it and colour its children; click a greyed
    region to jump sideways; use the breadcrumbs to go back up. Only clicks
    rerun the app, and the map itself is never reloaded.

    Parameters
    ----------
    levels:
        The hierarchy, top level first. See :class:`DrillLevel`.
    value_column:
        Default column to colour by (a level can override it).
    key:
        Unique key; use different keys for several maps on one page.
    colors:
        Colours of the linear colour scale (low -> high). The scale is
        recomputed for the regions on screen, so every level has contrast.
    border_color:
        Outline colour of the coloured regions.
    coordinate_precision:
        Decimals kept in the coordinates sent to the browser (5 is about
        1 m for lat/lon). ``None`` sends them unrounded.
    map_kwargs:
        Extra keyword arguments for ``folium.Map`` (e.g. ``{"min_zoom": 3}``).
        They must not depend on the selection, or the map will reload.

    Returns
    -------
    DrillDownResult
    """
    _validate(levels, value_column)
    path_key, leaf_key, map_key = _state_keys(key)
    st.session_state.setdefault(path_key, [])
    st.session_state.setdefault(leaf_key, None)

    n = len(levels)
    path: list[str] = list(st.session_state[path_key])[: n - 1]
    leaf: str | None = st.session_state[leaf_key]

    def col_of(i: int) -> str:
        return levels[i].value_column or value_column  # type: ignore[return-value]

    def label_of(i: int) -> str:
        return value_label or col_of(i)

    # ---- click handling (runs before the script reruns) -------------------
    def on_click() -> None:
        output = st.session_state.get(map_key) or {}
        props = (output.get("last_active_drawing") or {}).get("properties") or {}
        if _LEVEL_PROP not in props:
            return
        clicked_level = int(props[_LEVEL_PROP])
        clicked_path = json.loads(props[_PATH_PROP])
        if clicked_level < n - 1:
            st.session_state[path_key] = clicked_path
            st.session_state[leaf_key] = None
        else:  # deepest level: select it, don't drill further
            st.session_state[path_key] = clicked_path[:-1]
            st.session_state[leaf_key] = clicked_path[-1]

    # ---- breadcrumbs ------------------------------------------------------
    if show_breadcrumbs:
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.button(
                root_label,
                key=f"{key}__crumb_root",
                type="tertiary",
                icon=":material/public:",
                disabled=not path,
                on_click=reset_drilldown,
                args=(key, ()),
            )
            for i, name in enumerate(path):
                st.button(
                    name,
                    key=f"{key}__crumb_{i}",
                    type="tertiary",
                    icon=":material/chevron_right:",
                    disabled=i == len(path) - 1,
                    on_click=reset_drilldown,
                    args=(key, path[: i + 1]),
                )

    # ---- base map: identical on every rerun --------------------------------
    top = levels[0].data
    top_bounds = _bounds(top)
    center = [(top_bounds[0][0] + top_bounds[1][0]) / 2, (top_bounds[0][1] + top_bounds[1][1]) / 2]
    m = folium.Map(location=center, zoom_start=4, tiles=tiles, zoom_snap=0.25, **(map_kwargs or {}))
    # No browser focus rectangle around clicked shapes, and slightly oversized
    # tiles so fractional zoom levels don't show seams between them.
    m.get_root().header.add_child(
        Element(
            "<style>.leaflet-interactive:focus{outline:none;}"
            ".leaflet-container img.leaflet-tile{width:256.5px!important;height:256.5px!important;"
            "mix-blend-mode:normal!important;}</style>"
        )
    )

    shape_style = {"color": border_color, "weight": 0.8, "fillOpacity": 0.85}
    highlight = {"weight": 2.5, "color": "#222222", "fillOpacity": 0.95}
    top_cmap = _colormap(top[col_of(0)], colors, label_of(0))
    _geojson(
        0, levels, top,
        value_column=col_of(0), value_label=label_of(0),
        style=_choropleth_style(col_of(0), top_cmap, shape_style, missing_color),
        highlight=highlight, name=levels[0].name, precision=coordinate_precision,
    ).add_to(m)

    # ---- dynamic layer: everything that depends on the selection ----------
    fg = folium.FeatureGroup(name="drilldown", control=False)
    context_style = {"fillColor": context_color, "color": "#bdbdbd", "weight": 0.6, "fillOpacity": 1}
    context_highlight = {"fillColor": "#d6d6d6", "color": "#666666", "weight": 1.5}
    for i in range(len(path)):
        # siblings of each selected ancestor, greyed out but clickable
        _geojson(
            i, levels, _filter(i, levels, path[:i]),
            value_column=col_of(i), value_label=label_of(i),
            style=lambda _f, s=context_style: s,
            highlight=context_highlight, name=f"{levels[i].name} (context)", precision=coordinate_precision,
        ).add_to(fg)

    depth = len(path)
    shown = _filter(depth, levels, path)
    cmap = _colormap(shown[col_of(depth)], colors, label_of(depth)) if depth else top_cmap
    if depth:
        _geojson(
            depth, levels, shown,
            value_column=col_of(depth), value_label=label_of(depth),
            style=_choropleth_style(col_of(depth), cmap, shape_style, missing_color),
            highlight=highlight, name=levels[depth].name, precision=coordinate_precision,
        ).add_to(fg)

    if leaf is not None:
        leaf_rows = shown[shown[levels[-1].key].astype(str) == leaf]
        if not leaf_rows.empty:
            folium.GeoJson(
                leaf_rows[[leaf_rows.geometry.name]].to_json(drop_id=True),
                style_function=lambda _: {"fill": False, "color": "#e4572e", "weight": 3},
                interactive=False,
            ).add_to(fg)

    target = _bounds(shown) or top_bounds
    if leaf is None:  # don't move the camera when only a leaf gets selected
        fg.add_child(_FlyToBounds(target, padding, max_zoom, fly_duration))

    st_folium(
        m,
        key=map_key,
        height=height,
        use_container_width=True,
        feature_group_to_add=fg,
        returned_objects=["last_object_clicked_count", "last_active_drawing"],
        on_change=on_click,
    )

    if show_legend and cmap is not None:
        st.html(_legend_html(cmap, label_of(depth), legend_format))

    return DrillDownResult(
        path=tuple(path),
        selection={levels[i].name: v for i, v in enumerate(path)},
        level=levels[depth],
        data=shown,
        clicked_leaf=leaf,
        depth=depth,
    )
