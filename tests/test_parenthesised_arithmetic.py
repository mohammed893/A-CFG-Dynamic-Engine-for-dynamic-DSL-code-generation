"""Parentheses group arithmetic anywhere an expression can appear."""

import pytest

from app.etl.controllers import compile_to_python, execute_python_code


@pytest.fixture
def csv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "p.csv").write_text("a,b,c\n1,2,3\n4,5,6\n")


def run(query):
    code = compile_to_python(query)
    assert code.is_success(), code.unwrap_error()
    result = execute_python_code(code.unwrap())
    assert result.is_success(), result.unwrap_error().message
    return result.unwrap()


@pytest.mark.parametrize(
    "select, expected",
    [
        ("(a + b) * c", [9, 54]),
        ("a * (b + c)", [5, 44]),
        ("a - (b - c)", [2, 5]),
        ("((a + b)) * c", [9, 54]),
        ("(a + b)", [3, 9]),
        ("a + b * c", [7, 34]),  # without parentheses nothing changed
    ],
)
def test_select_expression(csv, select, expected):
    frame = run(f"SELECT {select} AS n FROM {{csv:p.csv}};")
    assert frame["n"].tolist() == expected


def test_ndvi_style_ratio_may_start_with_a_parenthesis(csv):
    frame = run("SELECT (a - b) / (a + b) AS n FROM {csv:p.csv};")
    assert frame["n"].round(4).tolist() == [-0.3333, -0.1111]


def test_unnamed_groups_are_not_confused_with_plain_precedence(csv):
    frame = run("SELECT (a + b) * c, a + b * c FROM {csv:p.csv};")
    assert list(frame.columns) == ["open_a_plus_b_close_times_c", "a_plus_b_times_c"]
    assert frame.iloc[0].tolist() == [9, 7]


@pytest.mark.parametrize(
    "where, rows",
    [
        ("(a + b) * 2 > 5", [1, 4]),
        ("a * (b + 1) > 5", [4]),
        ("(a + b) > 5 AND (c > 1 OR a = 1)", [4]),
    ],
)
def test_where(csv, where, rows):
    assert run(f"SELECT a FROM {{csv:p.csv}} WHERE {where};")["a"].tolist() == rows


def test_order_by_and_group_by(csv):
    assert run("SELECT a FROM {csv:p.csv} ORDER BY (a + b) DESC;")["a"].tolist() == [4, 1]
    assert run("SELECT sum(a) FROM {csv:p.csv} GROUP BY (a + b);")["sum_a"].tolist() == [1, 4]


def test_unbalanced_parenthesis_is_still_a_syntax_error(csv):
    assert not compile_to_python("SELECT (a + b AS n FROM {csv:p.csv};").is_success()
