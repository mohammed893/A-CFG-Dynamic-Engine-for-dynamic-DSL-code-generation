"""
Turning an Earth Engine result table into a map.

Only values that are in the table are drawn: one coloured marker per pixel
returned for the chosen date, over the outline of the requested area.
"""

import folium
import pandas as pd
from branca.colormap import LinearColormap
from folium import plugins

#: Columns that locate a row rather than measure something.
NOT_VARIABLES = {"longitude", "latitude", "time", "id", "date"}

_COLOURS = ["#2c7bb6", "#abd9e9", "#ffffbf", "#fdae61", "#d7191c"]


def normalise(data: pd.DataFrame) -> pd.DataFrame:
    """A result of several datasets is joined on time, which leaves
    latitude_x / latitude_y (and so on) instead of one latitude. Put the
    locating columns back under their own names."""
    data = data.copy()
    for base in ("latitude", "longitude", "date"):
        if base in data.columns:
            continue
        parts = [c for c in data.columns if str(c).startswith(base + "_")]
        if parts:
            data[base] = data[parts].bfill(axis=1).iloc[:, 0]
    return data


def variables(data: pd.DataFrame) -> list:
    return [
        column
        for column in data.select_dtypes(include="number").columns
        if str(column).lower().split("_")[0] not in NOT_VARIABLES
    ]


def dates(data: pd.DataFrame) -> list:
    """The distinct dates, oldest first; row numbers if there is no date."""
    data = normalise(data)
    if "date" in data.columns:
        return sorted({str(value).split()[0] for value in data["date"].dropna()})
    return [f"Row {i + 1}" for i in range(len(data))]


def rows_for(data: pd.DataFrame, date: str) -> pd.DataFrame:
    data = normalise(data)
    if "date" in data.columns:
        return data[data["date"].astype(str).str.split().str[0] == date]
    return data.iloc[[int(date.split()[1]) - 1]]


def pixels(data: pd.DataFrame, date: str, variable: str, metadata: dict) -> list:
    """(latitude, longitude, value) for every measured pixel on that date;
    several measurements of one pixel that day are averaged."""
    rows = rows_for(data, date)
    found = []
    has_position = {"latitude", "longitude"} <= set(rows.columns)
    for _, row in rows.iterrows():
        if pd.isna(row[variable]):
            continue
        if has_position and pd.notna(row["latitude"]) and pd.notna(row["longitude"]):
            position = (float(row["latitude"]), float(row["longitude"]))
        else:
            position = (metadata["latitude"], metadata["longitude"])
        found.append((*position, float(row[variable])))
    by_position = {}
    for lat, lon, value in found:
        by_position.setdefault((lat, lon), []).append(value)
    return [
        (lat, lon, sum(values) / len(values))
        for (lat, lon), values in by_position.items()
    ]


def build_map(data: pd.DataFrame, metadata: dict, date: str, variable: str) -> folium.Map:
    centre = [metadata["latitude"], metadata["longitude"]]
    # openstreetmap.org refuses tile requests from a page opened as a local
    # file (no referrer): "403 Access blocked". Esri's public basemaps are
    # served to such pages and need no key. CartoDB now wants an API key.
    esri = "https://server.arcgisonline.com/ArcGIS/rest/services/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
    result = folium.Map(location=centre, zoom_start=12, tiles=None)
    folium.TileLayer(
        tiles=esri.format("World_Street_Map"),
        attr="Tiles &copy; Esri, HERE, Garmin, OpenStreetMap contributors",
        name="Streets",
        max_zoom=19,
    ).add_to(result)
    folium.TileLayer(
        tiles=esri.format("World_Imagery"),
        attr="Tiles &copy; Esri, Maxar, Earthstar Geographics",
        name="Satellite",
        max_zoom=19,
    ).add_to(result)

    if metadata["coordinates"]:
        outline = [[lat, lon] for lon, lat in metadata["coordinates"]]
        folium.Polygon(outline, color="#0066FF", weight=2, fill=False).add_to(result)
        result.fit_bounds(outline)
    elif metadata["radius"]:
        circle = folium.Circle(
            centre, radius=metadata["radius"], color="#0066FF", weight=2, fill=False
        )
        circle.add_to(result)
        d_lat = metadata["radius"] / 111_320
        d_lon = d_lat * 1.5
        result.fit_bounds(
            [[centre[0] - d_lat, centre[1] - d_lon], [centre[0] + d_lat, centre[1] + d_lon]]
        )
    else:
        folium.Marker(centre, tooltip="Requested point").add_to(result)

    points = pixels(data, date, variable, metadata)
    if points:
        values = [value for _, _, value in points]
        low, high = min(values), max(values)
        colours = LinearColormap(_COLOURS, vmin=low, vmax=high if high > low else low + 1)
        colours.caption = f"{variable} on {date}"
        for lat, lon, value in points:
            folium.CircleMarker(
                [lat, lon],
                radius=7,
                weight=1,
                color="#333333",
                fill=True,
                fill_color=colours(value),
                fill_opacity=0.85,
                tooltip=f"{variable}: {value:.4f}",
            ).add_to(result)
        colours.add_to(result)

    folium.LayerControl(collapsed=False).add_to(result)
    plugins.Fullscreen().add_to(result)
    return result
