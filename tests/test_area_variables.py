"""
Areas in Earth Engine queries: "AREA name = ...;" definitions used as
AREA(name), inline AREA(...) polygons and CIRCLE(...) areas.

Queries are compiled and the generated code is executed for real; only the
earthengine-api module itself is replaced, so the tests can see exactly what
would have been sent to Earth Engine.
"""

from unittest import mock

import pandas as pd
import pytest

from app.core.errors import ParserError
from app.core.gee_path import Circle, Polygon, parse_gee_path
from app.core.result_monad import Success
from app.etl.controllers import compile_to_python, execute_python_code

FARM = "((31.2,30), (31.3,30), (31.3,30.1))"
FARM_TEXT = "AREA((31.2,30),(31.3,30),(31.3,30.1))"
SOURCE = "gee:proj|ECMWF/ERA5_LAND/DAILY_AGGR|2024-01-01|2024-01-31"


@pytest.fixture
def earth_engine():
    """A fake `ee` that records the geometry and scale of every request."""
    requests = []

    class Collection:
        def __init__(self, dataset):
            self.dataset = dataset

        def filterDate(self, *_):
            return self

        def limit(self, _):
            return self

        def size(self):
            return mock.Mock(getInfo=lambda: 1)

        def first(self):
            return None

        def select(self, _):
            return self

        def getRegion(self, geometry, scale):
            requests.append((self.dataset, geometry, scale))
            rows = [
                ["id", "longitude", "latitude", "time", f"band_{len(requests)}"],
                ["a", 31.25, 30.05, 1700000000000, 1.5],
            ]
            return mock.Mock(getInfo=lambda: rows)

    class Point:
        def __init__(self, coordinates):
            self.coordinates = tuple(coordinates)

        def buffer(self, metres):
            return ("circle", self.coordinates, metres)

    fake = mock.MagicMock()
    fake.ImageCollection = Collection
    fake.Geometry.Point = Point
    fake.Geometry.Polygon = lambda rings: ("polygon", [tuple(p) for p in rings[0]])
    fake.EEException = type("EEException", (Exception,), {})

    with mock.patch("app.etl.data.remote.gee.google_earth_api_data_collector.ee", fake):
        yield requests


def compiled(query):
    result = compile_to_python(query)
    assert isinstance(result, Success), result.unwrap_error()
    return result.unwrap()


def run(query):
    result = execute_python_code(compiled(query))
    assert isinstance(result, Success), result.unwrap_error().message
    return result.unwrap()


def error_of(query):
    result = compile_to_python(query)
    assert not isinstance(result, Success), result.unwrap()
    error = result.unwrap_error()
    assert isinstance(error, ParserError), error
    return error.message


RING = ("polygon", [(31.2, 30.0), (31.3, 30.0), (31.3, 30.1), (31.2, 30.0)])


def test_named_polygon_reaches_earth_engine(earth_engine):
    data = run(f"AREA farm = {FARM};\nSELECT * FROM {{{SOURCE}|AREA(farm)}};")
    assert not data.empty
    assert earth_engine == [("ECMWF/ERA5_LAND/DAILY_AGGR", RING, 1000)]


def test_named_circle_reaches_earth_engine(earth_engine):
    run(f"area field = circle((31.25, 30.05), 5000);\nSELECT * FROM {{{SOURCE}|AREA(field)}};")
    assert earth_engine == [
        ("ECMWF/ERA5_LAND/DAILY_AGGR", ("circle", (31.25, 30.05), 5000.0), 1000)
    ]


def test_small_circle_is_sampled_finely_and_a_given_scale_wins(earth_engine):
    run(f"SELECT * FROM {{{SOURCE}|CIRCLE((31.25,30.05), 300)}};")
    run(f"SELECT * FROM {{{SOURCE}|_|_|30|CIRCLE((31.25,30.05), 300)}};")
    assert [scale for _, _, scale in earth_engine] == [150.0, 30.0]


def test_one_area_is_used_by_both_sides_of_a_join(earth_engine):
    run(
        f"AREA farm = {FARM};\n"
        "SELECT * FROM {gee:p|ds/one|2024-01-01|2024-01-31|AREA(farm)} AS a\n"
        "JOIN {gee:p|ds/two|2024-01-01|2024-01-31|AREA(farm)} AS b ON a.time == b.time;"
    )
    assert [(dataset, geometry) for dataset, geometry, _ in earth_engine] == [
        ("ds/one", RING),
        ("ds/two", RING),
    ]


def test_several_areas_in_one_query():
    code = compiled(
        f"AREA a = {FARM};\nAREA b = CIRCLE((-1.5, 30), 100);\n"
        f"SELECT * FROM {{{SOURCE}|AREA(a)}} AS x "
        f"JOIN {{{SOURCE}|AREA(b)}} AS y ON x.time == y.time;"
    )
    assert FARM_TEXT in code and "CIRCLE((-1.5,30),100)" in code


def test_old_inline_form_still_works(earth_engine):
    run(f"SELECT * FROM {{{SOURCE}|_|_|_|AREA{FARM}}};")
    run(f"SELECT * FROM {{{SOURCE}|0|0|0|AREA{FARM}}};")
    assert [(geometry, scale) for _, geometry, scale in earth_engine] == [(RING, 1000)] * 2


def test_area_written_over_several_lines(earth_engine):
    run(
        "SELECT * FROM {gee:proj|[ds/one,\n  ds/two]|2024-01-01|2024-01-31|AREA(\n"
        "  (31.2,30),\n  (31.3,30),\n  (31.3,30.1)\n)};"
    )
    assert [geometry for _, geometry, _ in earth_engine] == [RING, RING]


def test_point_query_is_unchanged(earth_engine):
    run(f"SELECT * FROM {{{SOURCE}|31.2|30|500}};")
    ((_, point, scale),) = earth_engine
    assert point.coordinates == (31.2, 30.0) and scale == 500


def test_a_definition_does_not_leak_into_the_next_query():
    compiled(f"AREA farm = {FARM};\nSELECT * FROM {{{SOURCE}|AREA(farm)}};")
    assert "Area 'farm' is not defined" in error_of(
        f"SELECT * FROM {{{SOURCE}|AREA(farm)}};"
    )


@pytest.mark.parametrize(
    "definitions, area, message",
    [
        ("", "AREA(farm)", "Area 'farm' is not defined (defined areas: none)"),
        (f"AREA a = {FARM};", "AREA(b)", "defined areas: a"),
        (f"AREA a = {FARM}; AREA a = {FARM};", "AREA(a)", "defined twice"),
        ("AREA a = ((1,1), (2,2));", "AREA(a)", "at least 3"),
        ("AREA a = ((1,100), (2,2), (3,3));", "AREA(a)", "out of range"),
        ("AREA a = CIRCLE((31,30), 0);", "AREA(a)", "positive"),
        ("AREA a = SQUARE((31,30), 5);", "AREA(a)", "CIRCLE"),
        ("POLY a = ((1,1),(2,2),(3,1));", "AREA(a)", "expected SELECT, or AREA"),
        ("", "AREA((1,1),(2,2))", "at least 3"),
        ("", "AREA((1,1),(2,2),oops)", "list of points"),
        ("", "CIRCLE((31,30))", "radius_in_metres"),
        ("", "AREA((1,1),(2,2),(3,1)", "list of points"),
    ],
)
def test_mistakes_are_reported_at_compile_time(definitions, area, message):
    assert message in error_of(f"{definitions}\nSELECT * FROM {{{SOURCE}|{area}}};")


def test_area_is_not_a_reserved_word():
    code = compiled("SELECT area, circle FROM {csv:area(1).csv} WHERE area > 3;")
    assert "area(1).csv" in code and "'area'" in code


@pytest.mark.parametrize(
    "query",
    [f"AREA farm = {FARM};", "SELECT * FROM {csv:a.csv}", "AREA farm = ((1,1)"],
)
def test_an_unfinished_query_says_so(query):
    assert "ends too early" in error_of(query)


def test_error_line_numbers_do_not_accumulate_between_queries():
    query = "SELECT *\nFROM FROM {csv:a.csv};"
    assert "on line 2," in error_of(query)
    assert "on line 2," in error_of(query)


def test_gee_path_fields():
    source = parse_gee_path("{p|[a, b]|s|e|31|30|10}")
    assert source.datasets == ("a", "b") and source.scale == 10 and source.shape is None
    polygon = parse_gee_path(f"p|a|s|e|{FARM_TEXT}").shape
    assert polygon == Polygon(((31.2, 30.0), (31.3, 30.0), (31.3, 30.1)))
    assert parse_gee_path("p|a|s|e|CIRCLE((31,30),500)").shape == Circle(31, 30, 500)
    assert polygon.center() == pytest.approx((31.2666667, 30.0333333))
