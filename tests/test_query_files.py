"""Reading, writing and naming saved query files."""

from app.gui.vertical_tab_view.query_files import (
    default_filename,
    read_query_file,
    write_query_file,
)


def test_round_trip_keeps_arabic_text_and_line_breaks(tmp_path):
    path = tmp_path / "q.sql"
    text = 'select *\nfrom {csv:a.csv}\nwhere [city] == "القاهرة";'
    write_query_file(path, text)
    assert read_query_file(path) == text


def test_windows_line_endings_and_bom_are_normalised(tmp_path):
    path = tmp_path / "old.txt"
    path.write_bytes("﻿select *\r\nfrom x;".encode("utf-8"))
    assert read_query_file(path) == "select *\nfrom x;"


def test_default_name_uses_the_tab_title():
    assert default_filename("select * from x;", "Query 3") == "Query_3.sql"
    assert default_filename("select * from x;", "farm: a/b") == "farm_a_b.sql"
    assert default_filename("", "///") == "query.sql"


def test_default_name_describes_an_untitled_earth_engine_query():
    query = "select * from {gee:p|ECMWF/ERA5/DAILY|2020-01-01|2020-02-01|AREA(a)};"
    assert default_filename(query, "Query 1") == (
        "GEE_ECMWF_ERA5_DAILY_2020-01-01_to_2020-02-01.sql"
    )
    # A name the user chose wins.
    assert default_filename(query, "my farm") == "my_farm.sql"
