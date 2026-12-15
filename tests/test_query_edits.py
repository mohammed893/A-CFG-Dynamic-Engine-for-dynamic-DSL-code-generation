"""What the Insert into Query / Insert Area buttons do to the query text."""

import pytest

from app.etl.controllers import compile_to_python
from app.core.gee_path import Circle, Polygon
from app.gui.vertical_tab_view import query_edits as edits

CIRCLE = Circle(31.2, 30.1, 500)
JOIN = (
    "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100} "
    "INNER JOIN {gee:p|C/D|2024-01-01|2024-01-02|31|30|100} ON time = time;"
)


def compiles(query):
    code = compile_to_python(query)
    assert code.is_success(), code
    return code.unwrap()


def test_area_replaces_the_point_wherever_the_cursor_is():
    query = "SELECT *\nFROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100};"
    for cursor in (0, len(query), query.index("2024")):
        new_query, new_cursor, changed = edits.set_area(query, cursor, "farm", CIRCLE)
        assert changed == 1
        assert new_query == (
            "AREA farm = CIRCLE((31.2,30.1),500);\n"
            "SELECT *\nFROM {gee:p|A/B|2024-01-01|2024-01-02|AREA(farm)};"
        )
        assert new_query[:new_cursor].endswith("AREA(farm)")
    assert "CIRCLE((31.2,30.1),500)" in compiles(new_query)


def test_choosing_another_area_switches_the_query_over():
    query, _, _ = edits.set_area(JOIN, 0, "one", CIRCLE)
    polygon = Polygon(((31, 30), (32, 30), (32, 31)))
    query, _, changed = edits.set_area(query, 0, "two", polygon)
    assert changed == 2
    assert "AREA two = ((31,30),(32,30),(32,31));" in query
    assert query.count("|AREA(two)}") == 2
    assert query.index("AREA one") < query.index("AREA two") < query.index("SELECT")
    compiles(query)


def test_same_area_name_redefines_instead_of_duplicating():
    query, _, _ = edits.set_area(JOIN, 0, "farm", CIRCLE)
    query, _, _ = edits.set_area(query, 0, "farm", Circle(31.2, 30.1, 900))
    assert query.count("AREA farm =") == 1
    assert "900);" in query and "500);" not in query


def test_cursor_inside_one_source_changes_only_that_one():
    cursor = JOIN.index("C/D")
    query, _, changed = edits.set_area(JOIN, cursor, "farm", CIRCLE)
    assert changed == 1
    assert "|A/B|2024-01-01|2024-01-02|31|30|100}" in query
    assert "|C/D|2024-01-01|2024-01-02|AREA(farm)}" in query


def test_an_area_query_keeps_its_resolution():
    query = "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|_|_|250|AREA(old)};"
    query, _, _ = edits.set_area(query, 0, "farm", CIRCLE)
    assert "|2024-01-02|_|_|250|AREA(farm)}" in query


def test_comments_are_left_alone():
    query = (
        "/* AREA farm = old; {gee:x|y|a|b|1|2|3} */\n"
        "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100};"
    )
    query, _, changed = edits.set_area(query, 0, "farm", CIRCLE)
    assert changed == 1
    assert query.startswith("/* AREA farm = old; {gee:x|y|a|b|1|2|3} */\nAREA farm = CIRCLE")


def test_empty_editor_gets_a_complete_query():
    query, _, changed = edits.set_area("", 0, "farm", CIRCLE)
    assert changed == 1
    compiles(query)


def test_source_still_being_typed_gets_the_reference_at_the_cursor():
    query = "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|"
    new_query, cursor, changed = edits.set_area(query, len(query), "farm", CIRCLE)
    assert changed == 1
    assert new_query.endswith(query + "AREA(farm)")
    assert cursor == len(new_query)


def test_query_without_earth_engine_only_gets_the_definition():
    query = "SELECT * FROM {csv:a.csv};"
    new_query, _, changed = edits.set_area(query, 0, "farm", CIRCLE)
    assert changed == 0
    assert new_query == "AREA farm = CIRCLE((31.2,30.1),500);\n" + query


def test_satellite_replaces_the_dataset_of_the_source():
    query = "SELECT * FROM {gee:p|A/B|2024-01-01|2024-01-02|31|30|100};"
    new_query, cursor = edits.set_dataset(query, 0, "NASA/X")
    assert new_query == query.replace("A/B", "NASA/X")
    assert new_query[:cursor].endswith("p|NASA/X")


def test_satellite_is_added_to_a_dataset_list_once():
    query = "SELECT * FROM {gee:p|[A/B]|2024-01-01|2024-01-02|31|30|100};"
    query, _ = edits.set_dataset(query, 0, "C/D")
    query, _ = edits.set_dataset(query, 0, "C/D")
    assert "|[A/B,C/D]|" in query


def test_satellite_with_several_sources_needs_the_cursor_in_one():
    with pytest.raises(edits.AmbiguousSource):
        edits.set_dataset(JOIN, 0, "NASA/X")
    query, _ = edits.set_dataset(JOIN, JOIN.index("C/D"), "NASA/X")
    assert "|A/B|" in query and "|NASA/X|" in query


def test_satellite_without_a_source_is_left_to_the_caller():
    assert edits.set_dataset("SELECT * FROM {csv:a.csv};", 0, "NASA/X") is None


def test_satellite_template_compiles():
    query, _ = edits.with_template("", 0, "NASA/X", "2024-01-01", "2024-01-31")
    assert "NASA/X" in compiles(query)


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Nile Delta (2)", "Nile_Delta_2"),
        ("7 wells", "area_7_wells"),
        ("select", "select_area"),
        ("Count", "Count_area"),
        ("الدلتا", "area_3"),
    ],
)
def test_names_from_a_csv_become_names_the_language_accepts(name, expected):
    assert edits.area_identifier(name, 3) == expected
    query, _, _ = edits.set_area(JOIN, 0, expected, CIRCLE)
    compiles(query)


def test_square_around_a_point_has_the_requested_size():
    square = edits.square_around(31.0, 60.0, 1000)
    lons = [p[0] for p in square.points]
    lats = [p[1] for p in square.points]
    assert max(lats) - min(lats) == pytest.approx(2000 / 111_320, rel=1e-3)
    # at 60 degrees a degree of longitude is half as long
    assert max(lons) - min(lons) == pytest.approx(4000 / 111_320, rel=1e-3)
