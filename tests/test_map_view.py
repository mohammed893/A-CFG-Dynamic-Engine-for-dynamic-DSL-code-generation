"""The map view draws the real result of a query, for points and areas."""

import datetime

import pandas as pd
import pytest

from app.etl.controllers import compile_to_python
from app.gui.vertical_tab_view.gee_metadata import extract_gee_metadata

map_data = pytest.importorskip(
    "app.gui.results_frame.table_result_frame.map_data",
    reason="needs folium",
)


def python_for(query):
    result = compile_to_python(query)
    assert result.is_success(), result
    return result.unwrap()


def table():
    day = datetime.date(2024, 1, 1)
    return pd.DataFrame(
        {
            "date": [day, day, day],
            "temperature": [1.0, 3.0, 5.0],
            "time": [1, 2, 3],
            "longitude": [31.1, 31.1, 31.2],
            "latitude": [30.1, 30.1, 30.2],
        }
    )


def test_metadata_of_a_point_query():
    meta = extract_gee_metadata(
        python_for("SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100};")
    )[0]
    assert (meta["longitude"], meta["latitude"], meta["scale"]) == (31, 30, 100)
    assert not meta["is_area"] and meta["dataset"] == "A/B"


def test_metadata_of_named_areas():
    code = python_for(
        "AREA c = CIRCLE((31.2,30.1), 500);\n"
        "AREA s = ((31,30),(32,30),(32,31));\n"
        "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|AREA(c)} "
        "INNER JOIN {gee:p|C/D|2024-01-01|2024-01-02|AREA(s)} ON time = time;"
    )
    circle, polygon = extract_gee_metadata(code)
    assert circle["radius"] == 500 and circle["longitude"] == 31.2
    assert polygon["coordinates"] == [[31, 30], [32, 30], [32, 31]]


def test_non_gee_queries_have_no_metadata():
    assert extract_gee_metadata(python_for("SELECT * FROM {csv:a.csv};")) is None
    assert extract_gee_metadata("this is not python (") is None


def test_only_measurements_are_offered_as_variables():
    assert map_data.variables(table()) == ["temperature"]


def test_pixels_are_the_values_in_the_table():
    meta = {"latitude": 0, "longitude": 0}
    assert map_data.pixels(table(), "2024-01-01", "temperature", meta) == [
        (30.1, 31.1, 2.0),  # two readings of one pixel, averaged
        (30.2, 31.2, 5.0),
    ]


def test_columns_suffixed_by_a_join_are_still_found():
    joined = table().rename(columns={c: f"{c}_x" for c in ("date", "latitude", "longitude")})
    joined["latitude_y"] = joined["latitude_x"]
    joined["longitude_y"] = joined["longitude_x"]
    assert map_data.dates(joined) == ["2024-01-01"]
    assert map_data.variables(joined) == ["temperature"]
    found = map_data.pixels(joined, "2024-01-01", "temperature", {})
    assert [p[:2] for p in found] == [(30.1, 31.1), (30.2, 31.2)]


@pytest.mark.parametrize(
    "shape, drawn",
    [
        ({"coordinates": [[31, 30], [32, 30], [32, 31]], "radius": None}, "L.polygon("),
        ({"coordinates": [], "radius": 750.0}, '"radius": 750.0'),
        ({"coordinates": [], "radius": None}, "Requested point"),
    ],
)
def test_map_draws_the_requested_shape(shape, drawn):
    meta = {"latitude": 30.1, "longitude": 31.1, **shape}
    html = map_data.build_map(table(), meta, "2024-01-01", "temperature").get_root().render()
    assert drawn in html
    assert html.count("L.circleMarker(") == 2


def test_map_tiles_work_when_opened_from_a_file():
    # openstreetmap.org answers "403 Access blocked" to pages opened as files.
    meta = {"latitude": 30.1, "longitude": 31.1, "coordinates": [], "radius": None}
    html = map_data.build_map(table(), meta, "2024-01-01", "temperature").get_root().render()
    assert "tile.openstreetmap.org" not in html
    assert "World_Street_Map" in html and "World_Imagery" in html  # streets + satellite
    assert "cartocdn" not in html  # needs an API key now
