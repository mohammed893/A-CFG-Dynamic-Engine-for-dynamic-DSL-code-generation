"""
Errors raised while a query runs are explained in plain words, and an Earth
Engine query that returns nothing says why. The error texts below are the
ones the real engine produces.
"""

import pytest

from app.core import error_hints
from app.etl.controllers import compile_to_python, execute_python_code


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "t.csv").write_text("a,b,s\n1,2,x\n3,4,y\n")


def run(query):
    code = compile_to_python(query).unwrap()
    result = execute_python_code(code)
    assert not result.is_success(), "the query was expected to fail"
    return result.unwrap_error()


@pytest.mark.parametrize(
    "query, headline, advice",
    [
        ("SELECT zzz FROM {csv:t.csv};", "no column 'zzz'", "Columns here: a, b, s"),
        ("SELECT a FROM {csv:t.csv} WHERE zzz > 1;", "no column 'zzz'", None),
        ("SELECT a FROM {csv:t.csv} ORDER BY zzz;", "no column 'zzz'", None),
        ("SELECT a FROM {csv:nofile.csv};", "'nofile.csv' was not found", None),
        ("SELECT a FROM {csv:t.csv} WHERE s > 1;", "text with a number", None),
        ("SELECT a, sum(b) FROM {csv:t.csv} GROUP BY zzz;", "neither grouped nor aggregated", None),
    ],
)
def test_real_failures_get_an_explanation(table, query, headline, advice):
    error = run(query)
    assert error.explanation is not None, error.message
    assert headline in error.explanation[0]
    if advice:
        assert advice in error.explanation[1]


def test_a_misspelt_column_suggests_the_right_one(table):
    error = run("SELECT aa FROM {csv:t.csv};")
    assert "Did you mean 'a'?" in error.explanation[1]


def test_missing_database_table(tmp_path):
    explained = error_hints.explain(Exception("Execution failed on sql 'select * from t;': (sqlite3.OperationalError) no such table: t"))
    assert "no table 't'" in explained[0]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Earth Engine client library not initialized. Run `ee.Initialize()`", "not signed in"),
        ("Not signed up for Earth Engine or project is not registered", "not set up for Earth Engine"),
        ("Caller does not have required permission to use project x", "refused access"),
        ("Collection.load: Collection asset 'FOO/BAR' not found.", "does not know this dataset"),
        ("Image.select: Band pattern 'B99' did not match any bands.", "no band called 'b99'"),
        ("User memory limit exceeded.", "too big"),
        ("Total request size (60000000 bytes) must be less than or equal to 50331648 bytes. Too many pixels", "too big"),
        ("HTTPSConnectionPool(host='earthengine.googleapis.com'): Max retries exceeded", "internet"),
        ("Too many requests (429)", "limiting"),
    ],
)
def test_earth_engine_and_network_texts(text, expected):
    headline, advice = error_hints.explain(Exception(text))
    assert expected.lower() in headline.lower()
    assert advice


def test_unknown_errors_are_left_alone():
    assert error_hints.explain(Exception("something nobody has seen")) is None


@pytest.mark.parametrize(
    "dataset, start, end, expected",
    [
        ("ECMWF/ERA5/DAILY", "2024-01-01", "2024-01-08", "no data after 2020-07-09"),
        ("NASA/SMAP/SPL3SMP_E/005", "2024-02-01", "2024-02-10", "SPL3SMP_E/006"),
        ("LANDSAT/LC08/C02/T1_L2", "2005-01-01", "2005-02-01", "starts on 2013-03-18"),
        ("ECMWF/ERA5_LAND/DAILY_AGGR", "2024-03-05", "2024-03-01", "end date is not after"),
        ("SOME/OTHER", "2024-01-01", "2024-01-08", "dataset ID"),
    ],
)
def test_empty_earth_engine_result_says_why(dataset, start, end, expected):
    headline, advice = error_hints.explain_empty_gee(
        [{"dataset": dataset, "start_date": start, "end_date": end}]
    )
    assert "no data" in headline
    assert expected in advice
