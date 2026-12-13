"""
End-to-end tests of the SQL-like DSL compiler (app.compiler) and ETL
pipeline (app.etl), exercised the same way the GUI does: compile a query
string to Python, execute that Python, and check the resulting DataFrame.

Run with:  pytest tests/test_compiler.py
"""

import os

import pandas as pd
import pytest

from app.core.result_monad import Success
from app.etl.controllers import compile_to_python, execute_python_code


def run_query(query):
    """Compile + execute a query, returning the resulting DataFrame.
    Raises an AssertionError with the generated code attached if either
    step fails, so a failing test shows you exactly what went wrong."""
    result = compile_to_python(query)
    assert isinstance(result, Success), f"compile failed: {result.unwrap_error()}"
    code = result.unwrap()
    exec_result = execute_python_code(code)
    assert isinstance(exec_result, Success), (
        f"execution failed: {exec_result.unwrap_error().message}\n"
        f"--- generated code ---\n{code}"
    )
    return exec_result.unwrap()


# ---------------------------------------------------------------------------
# Plain SELECT (no JOIN)
# ---------------------------------------------------------------------------

def test_select_all_columns(datasets):
    df = run_query(f"SELECT * FROM {{csv:{datasets['areas']}}} LIMIT 5;")
    assert list(df.columns) == ["name", "longitude", "latitude"]
    assert len(df) == 3


def test_select_specific_columns(datasets):
    df = run_query(f"SELECT name, longitude FROM {{csv:{datasets['areas']}}};")
    assert list(df.columns) == ["name", "longitude"]


def test_where_order_by_limit(datasets):
    df = run_query(
        f"SELECT name, cost FROM {{csv:{datasets['people']}}} WHERE cost > 5000 "
        f"ORDER BY cost DESC LIMIT 2;"
    )
    assert len(df) == 2
    assert df.iloc[0]["name"] == "Cara"


def test_tail(datasets):
    df = run_query(
        f"SELECT name FROM {{csv:{datasets['people']}}} ORDER BY id ASC TAIL 2;"
    )
    assert df["name"].tolist() == ["Dan", "Eve"]


# ---------------------------------------------------------------------------
# AND/OR/NOT operator precedence
#
# Regression tests for a grammar bug where WHERE had no declared operator
# precedence at all. PLY resolved the resulting shift/reduce conflicts by
# always shifting (its LALR default), which grouped a multi-operator
# condition by raw left-to-right parse order instead of the conventional
# "NOT, then AND, then OR" precedence every SQL-like language uses -
# silently changing which rows a query without explicit parentheses
# matched. people.csv: Alice/doctor/5200, Bob/doctor/4800,
# Cara/developer/6100, Dan/developer/5900, Eve/worker/3000.
# ---------------------------------------------------------------------------


def test_and_binds_tighter_than_or_without_parens(datasets):
    # Correct precedence: (profession == "doctor" AND cost > 5000) OR profession == "worker"
    #   Alice: doctor AND 5200>5000 -> True;  matches via the AND side
    #   Eve:   worker                -> True;  matches via the OR side
    # The previously-buggy shift-by-default parse instead grouped this as
    # profession == "doctor" AND (cost > 5000 OR profession == "worker"),
    # which silently drops Eve (she is not a doctor, so the AND is False
    # regardless of the OR inside it) even though "profession == worker"
    # should unconditionally qualify her.
    df = run_query(
        f'SELECT name FROM {{csv:{datasets["people"]}}} '
        f'WHERE profession == "doctor" AND cost > 5000 OR profession == "worker";'
    )
    assert set(df["name"]) == {"Alice", "Eve"}


def test_or_binds_looser_than_and_either_order(datasets):
    # Same precedence, operands reversed (OR appears first in the text):
    # profession == "worker" OR profession == "doctor" AND cost > 5000
    # must parse identically to the AND-first version above.
    df = run_query(
        f'SELECT name FROM {{csv:{datasets["people"]}}} '
        f'WHERE profession == "worker" OR profession == "doctor" AND cost > 5000;'
    )
    assert set(df["name"]) == {"Alice", "Eve"}


def test_not_binds_to_single_condition_not_whole_and_chain(datasets):
    # Correct precedence: (NOT profession == "doctor") AND cost > 5000
    #   Cara (developer, 6100) and Dan (developer, 5900) match.
    # The previously-buggy parse instead grouped this as
    # NOT (profession == "doctor" AND cost > 5000), which wrongly pulls in
    # Bob (a doctor who fails the cost test) and Eve (not a doctor, so the
    # inner AND is already False and NOT flips it to True) while still
    # correctly including Cara and Dan - i.e. it returns a different set
    # rather than erroring, which is what makes the bug silent.
    df = run_query(
        f'SELECT name FROM {{csv:{datasets["people"]}}} '
        f'WHERE NOT profession == "doctor" AND cost > 5000;'
    )
    assert set(df["name"]) == {"Cara", "Dan"}


def test_explicit_parens_still_force_their_own_grouping(datasets):
    # Parentheses already worked correctly before this fix and must keep
    # working: NOT (profession == "doctor" AND cost > 5000) is a
    # deliberately different query from the test above, and should match
    # everyone except Alice (the one doctor who clears the cost bar).
    df = run_query(
        f'SELECT name FROM {{csv:{datasets["people"]}}} '
        f'WHERE NOT (profession == "doctor" AND cost > 5000);'
    )
    assert set(df["name"]) == {"Bob", "Cara", "Dan", "Eve"}


def test_distinct(datasets):
    df = run_query(f"SELECT DISTINCT profession FROM {{csv:{datasets['people']}}};")
    assert sorted(df["profession"].tolist()) == ["developer", "doctor", "worker"]


def test_group_by_aggregation(datasets):
    df = run_query(
        f"SELECT profession, mean(cost) FROM {{csv:{datasets['people']}}} "
        f"GROUP BY profession;"
    )
    assert len(df) == 3


def test_limit_zero_returns_empty_frame_with_columns(datasets):
    df = run_query(f"SELECT * FROM {{csv:{datasets['areas']}}} LIMIT 0;")
    assert len(df) == 0
    assert list(df.columns) == ["name", "longitude", "latitude"]


# ---------------------------------------------------------------------------
# INSERT
# ---------------------------------------------------------------------------

def test_insert_writes_correct_values_and_no_index_column(tmp_path):
    target = str(tmp_path / "insert_target.csv")
    # This DSL's string literals are double-quoted only (see t_STRING in
    # app/compiler/lex.py) - single quotes are not valid syntax here.
    query = f'INSERT INTO {{csv:{target}}} (name, age) VALUES ("Alice", 30);'

    result = compile_to_python(query)
    assert isinstance(result, Success), result.unwrap_error()
    exec_result = execute_python_code(result.unwrap())
    assert isinstance(exec_result, Success), exec_result.unwrap_error().message

    assert os.path.exists(target)
    written = pd.read_csv(target)
    assert list(written.columns) == ["name", "age"]
    assert written.iloc[0]["name"] == "Alice"  # not the literal '"Alice"'
    assert int(written.iloc[0]["age"]) == 30


# ---------------------------------------------------------------------------
# Whitespace inside a {type:path} datasource literal - a query written
# with readability spaces ("{ csv: path }") must resolve to the exact
# same (type, path) as the tightly-written form. The lexer's t_DATASOURCE
# only strips the literal's outer braces, not whitespace inside them, so
# without app.core.query_utils.parse_datasource stripping both halves
# after the type:path split, a leading/trailing space here silently
# becomes part of the type name or the path - e.g. " csv" rather than
# "csv", which no datasource registry recognizes, so the query fails with
# a "not supported datasource type" error that gives no hint why. A user
# following along with this project hit exactly this typing the query
# with spaces inside the braces, the way GUI-inserted datasource
# placeholders are formatted.
# ---------------------------------------------------------------------------

def test_select_datasource_with_spaces_inside_braces(datasets):
    df = run_query(f"SELECT * FROM {{ csv: {datasets['areas']} }} LIMIT 5;")
    assert list(df.columns) == ["name", "longitude", "latitude"]
    assert len(df) == 3


def test_join_datasource_with_spaces_inside_braces(datasets):
    query = (
        f"SELECT A.name, B.temperature FROM {{ csv: {datasets['areas']} }} AS A "
        f"JOIN {{ csv: {datasets['weather']} }} AS B ON A.name = B.name;"
    )
    df = run_query(query)
    assert sorted(df["name"]) == ["Linz", "Ras Ghareb", "Wadi Araba"]


def test_insert_datasource_with_spaces_inside_braces(tmp_path):
    target = str(tmp_path / "insert_target_spaced.csv")
    query = f'INSERT INTO {{ csv: {target} }} (name, age) VALUES ("Alice", 30);'

    result = compile_to_python(query)
    assert isinstance(result, Success), result.unwrap_error()
    exec_result = execute_python_code(result.unwrap())
    assert isinstance(exec_result, Success), exec_result.unwrap_error().message

    assert os.path.exists(target)
    written = pd.read_csv(target)
    assert written.iloc[0]["name"] == "Alice"
    assert int(written.iloc[0]["age"]) == 30


# ---------------------------------------------------------------------------
# Error handling: malformed input should fail cleanly, not crash
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "query",
    [
        pytest.param("THIS IS NOT SQL AT ALL;", id="garbage_input"),
        pytest.param("SELECT FROM ;", id="missing_columns"),
        pytest.param("SELECT * FROM", id="unterminated_query"),
    ],
)
def test_malformed_sql_fails_to_compile(query):
    result = compile_to_python(query)
    assert not isinstance(result, Success), (
        f"expected {query!r} to fail to compile, but it produced: {result.unwrap()}"
    )


def test_malformed_join_fails_to_compile(datasets):
    # ON clause with no comparison (A.name alone, not A.name = B.name).
    query = (
        f"SELECT * FROM {{csv:{datasets['areas']}}} AS A "
        f"JOIN {{csv:{datasets['weather']}}} ON A.name;"
    )
    result = compile_to_python(query)
    assert not isinstance(result, Success)
