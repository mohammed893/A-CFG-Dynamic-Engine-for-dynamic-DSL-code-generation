"""
The Compile button re-indents the query. That must never change what the
query means - in particular not the content of a {type:path} datasource.
"""

import pytest

from app.core.result_monad import Success
from app.etl.controllers import compile_to_python
from app.gui.vertical_tab_view.query_format import format_query

LITERALS = [
    "{csv:data/order by/select.csv}",
    "{csv:/home/u/My Files/and or/data.csv}",
    "{csv:C:\\data\\group by\\from where.csv}",
    "{gee:my-proj|[a/b, c/d]|2024-01-01|2024-01-31|31.2|30.0|1000}",
    "{gee:p|a/b|2024-01-01|2024-01-31|0|0|0|AREA((31.2,30.0),(31.3,30.0),(31.3,30.1))}",
]


@pytest.mark.parametrize("literal", LITERALS)
def test_datasource_literal_is_left_exactly_as_written(literal):
    assert literal in format_query(f"select * from {literal};")


def test_string_literal_is_left_exactly_as_written():
    query = 'select * from {csv:a.csv} where [name] == "  order by  and {x} ";'
    assert '"  order by  and {x} "' in format_query(query)


@pytest.mark.parametrize(
    "query",
    [
        "select * from {csv:data/order by/select.csv} where age == 30;",
        "select * from {csv:/My Files/and or/data.csv};",
        '/* "{" in a comment */ select * from {csv:a and b.csv};',
        "select [order], sum([amount]) from {csv:a.csv} group by [order];",
        "select * from {csv:a.csv} where age > 3 and age < 9 order by age desc limit 2;",
    ],
)
def test_formatting_does_not_change_the_compiled_code(query):
    original = compile_to_python(query)
    formatted = compile_to_python(format_query(query))
    assert isinstance(original, Success) and isinstance(formatted, Success)
    assert formatted.unwrap() == original.unwrap()


def test_query_is_still_tidied():
    assert format_query("select * from {csv:a.csv} where age == 1;") == (
        "select *\nfrom {csv:a.csv}\nwhere age == 1;"
    )


@pytest.mark.parametrize(
    "definitions",
    [
        "AREA delta = ((31,30.9),(31.2,30.9),(31.2,31.1));",
        "/* the fields */\nAREA a = CIRCLE((31.2, 30.1), 500);\nAREA b = ((31,30),(32,30),(32,31));",
    ],
)
def test_area_definitions_are_left_as_written(definitions):
    query = (
        definitions
        + " select * from {gee:p|a/b|2024-01-01|2024-01-31|AREA(a)} where [x] > 1;"
    )
    formatted = format_query(query)
    assert formatted.startswith(definitions + "\nselect *\nfrom {gee:")
    assert format_query(formatted) == formatted
