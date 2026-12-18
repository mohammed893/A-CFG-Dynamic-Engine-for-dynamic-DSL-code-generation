"""
Tests for the TRAIN / TEST / PREDICT MODEL statements.

    TRAIN   MODEL name ON {src} TARGET col [FEATURES ...] [USING algo] [TYPE kind] [TEST_SIZE n] [WHERE ...];
    TEST    MODEL name ON {src} [WHERE ...];
    PREDICT MODEL name ON {src} [INTO {dst}] [WHERE ...];

Three things are checked:
  - the lexer/grammar: the three verbs are keywords only as the first word of
    a query, so columns called "test"/"train"/"predict" keep working;
  - the generated scripts run end to end through execute_python_code;
  - the generated scripts are STANDALONE: each one is also run as a separate
    Python process from a directory where `app` cannot be imported, which is
    what copying the code out of the Python view onto another machine means.

Models are written to ./models, so every test that runs a script first
changes into its own tmp_path.

Run with:  pytest tests/test_ml_commands.py
"""

import os
import sqlite3
import subprocess
import sys

import pandas as pd
import pytest

from app.compiler import lexer
from app.compiler.ml_codegen import MLCodegenError, build_ml_code, where_mask
from app.core.result_monad import Failure, Success
from app.etl.controllers import compile_to_python, execute_python_code

sklearn = pytest.importorskip("sklearn")


# ------------------------------------------------------------------- helpers


def compile_ok(query):
    result = compile_to_python(query)
    assert isinstance(result, Success), f"compile failed: {result.unwrap_error()}"
    return result.unwrap()


def compile_error(query):
    result = compile_to_python(query)
    assert isinstance(result, Failure), "expected a compile error"
    return str(result.unwrap_error())


def run(query):
    """Compile and execute; returns transformed_data."""
    code = compile_ok(query)
    outcome = execute_python_code(code)
    assert isinstance(outcome, Success), (
        f"execution failed: {outcome.unwrap_error().message}\n--- code ---\n{code}"
    )
    return outcome.unwrap()


def run_error(query):
    outcome = execute_python_code(compile_ok(query))
    assert isinstance(outcome, Failure), "expected the script to fail"
    return outcome.unwrap_error().message


def metrics_of(table):
    return dict(zip(table["metric"], table["value"]))


def token_types(query):
    lexer.lineno = 1
    lexer.input(query)
    return [(t.type, t.value) for t in lexer]


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """Run in an empty directory so ./models is isolated per test."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def classification_csv(workdir):
    """Two numeric features and one category that separate `label` cleanly."""
    rows = []
    for i in range(80):
        positive = i % 2 == 0
        rows.append(
            {
                "width": 10 + i % 7 + (30 if positive else 0),
                "weight": 5 + (i * 3) % 11 + (20 if positive else 0),
                "color": "red" if positive else "blue",
                "label": "big" if positive else "small",
            }
        )
    path = workdir / "items.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return str(path)


@pytest.fixture
def regression_csv(workdir):
    rows = [{"x1": i, "x2": i % 5, "y": 3.0 * i + 2.0 * (i % 5) + 1.0} for i in range(60)]
    path = workdir / "line.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return str(path)


# --------------------------------------------------------------------- lexer


def test_verbs_are_keywords_as_the_first_word():
    types = [t for t, _ in token_types("TRAIN MODEL m ON {csv:a.csv} TARGET y;")]
    assert types[0] == "TRAIN"
    assert token_types("test model m on {csv:a.csv};")[0][0] == "TEST"
    assert token_types("Predict Model m on {csv:a.csv};")[0][0] == "PREDICT"


def test_a_leading_comment_does_not_hide_the_keyword():
    assert token_types("/* score it */ TEST MODEL m ON {csv:a.csv};")[0][0] == "TEST"


def test_the_words_stay_plain_identifiers_anywhere_else():
    tokens = token_types("SELECT test, train FROM {csv:a.csv} WHERE predict > 1;")
    words = [(t, v) for t, v in tokens if v in ("test", "train", "predict")]
    assert words == [("SIMPLE_COLNAME", "test"), ("SIMPLE_COLNAME", "train"), ("SIMPLE_COLNAME", "predict")]


def test_a_select_with_columns_named_like_the_verbs_still_compiles():
    code = compile_ok("SELECT test, train FROM {csv:a.csv} WHERE predict > 1;")
    assert "etl.extract" in code


def test_other_words_of_the_statements_remain_usable_column_names():
    code = compile_ok("SELECT target, features, model, type FROM {csv:a.csv};")
    assert "etl.extract" in code

# ------------------------------------------------------------ compile errors


@pytest.mark.parametrize(
    "query, message",
    [
        ("TRAIN MODEL m ON {csv:a.csv};", "needs a TARGET"),
        ("TRAIN FOO m ON {csv:a.csv} TARGET y;", "expected MODEL"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y USING magic;", "Unknown algorithm"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y USING linear TYPE classification;", "cannot do classification"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y USING logistic TYPE regression;", "cannot do regression"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y TYPE clustering;", "TYPE must be one of"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y TEST_SIZE 1.5;", "TEST_SIZE must be"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y TEST_SIZE high;", "TEST_SIZE expects a number"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y TARGET z;", "given twice"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y FEATURES y, x;", "also listed in FEATURES"),
        ("TRAIN MODEL m ON {csv:a.csv} TARGET y BOGUS 3;", "not an option of TRAIN MODEL"),
        ("TRAIN MODEL m ON {mssql:srv|db|t} TARGET y;", "cannot be read"),
        ("TEST MODEL m ON {csv:a.csv} TARGET y;", "not an option of TEST MODEL"),
        ("PREDICT MODEL m ON {csv:a.csv} INTO {gee:x};", "cannot be written"),
        ("PREDICT MODEL m ON {sqlite:a.db};", "{sqlite:file.db|table}"),
        ("PREDICT MODEL m ON {sqlite:a.db|users; DROP TABLE x};", "Invalid sqlite table name"),
        ("TEST MODEL m ON {csv:a.csv}", "ends too early"),
    ],
)
def test_statement_mistakes_are_reported_at_compile_time(query, message):
    assert message in compile_error(query)


# ----------------------------------------------------------- TRAIN/TEST/PREDICT


def test_train_classification_reports_metrics_and_saves_the_model(classification_csv, workdir):
    table = run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    report = metrics_of(table)
    assert (workdir / "models" / "items.joblib").exists()
    assert report["task"] == "classification"
    assert report["algorithm"] == "random_forest"
    assert report["train_rows"] == 64 and report["test_rows"] == 16
    assert report["features"] == 3
    assert report["accuracy"] > 0.9
    assert {"precision", "recall", "f1"} <= set(report)


def test_train_regression_reports_error_metrics(regression_csv):
    table = run(f"TRAIN MODEL line ON {{csv:{regression_csv}}} TARGET y USING linear;")
    report = metrics_of(table)
    assert report["task"] == "regression"
    assert report["r2"] > 0.99
    assert report["rmse"] < 0.1
    assert {"mae", "rmse", "r2"} <= set(report)


@pytest.mark.parametrize("algorithm", ["random_forest", "decision_tree", "knn", "logistic"])
def test_every_classification_algorithm_trains_and_scores(classification_csv, algorithm):
    report = metrics_of(
        run(f"TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET label USING {algorithm};")
    )
    assert report["algorithm"] == algorithm
    assert report["accuracy"] > 0.85


@pytest.mark.parametrize("algorithm", ["random_forest", "decision_tree", "knn", "linear"])
def test_every_regression_algorithm_trains_and_scores(regression_csv, algorithm):
    report = metrics_of(run(f"TRAIN MODEL a ON {{csv:{regression_csv}}} TARGET y USING {algorithm};"))
    assert report["algorithm"] == algorithm
    assert report["r2"] > 0.8


def test_features_option_limits_what_the_model_uses(classification_csv):
    report = metrics_of(
        run(f"TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET label FEATURES width, weight;")
    )
    assert report["features"] == 2


def test_columns_named_like_aggregation_functions_work_in_options(workdir):
    path = workdir / "s.csv"
    pd.DataFrame({"Size": range(40), "count": range(40, 80), "y": [i % 2 for i in range(40)]}).to_csv(
        path, index=False
    )
    report = metrics_of(run(f"TRAIN MODEL a ON {{csv:{path}}} TARGET y FEATURES Size, count;"))
    assert report["features"] == 2


def test_test_size_zero_trains_and_evaluates_on_all_rows(classification_csv):
    report = metrics_of(run(f"TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET label TEST_SIZE 0;"))
    assert report["train_rows"] == 80
    assert report["test_rows"] == 0
    assert report["evaluated_on"] == "training rows"


def test_where_filters_the_training_rows(classification_csv):
    report = metrics_of(
        run(f'TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET label TEST_SIZE 0 WHERE color == "red";')
    )
    assert report["train_rows"] == 40


def test_type_overrides_the_inferred_task(workdir):
    # integer target with few distinct values is inferred as classification
    path = workdir / "n.csv"
    pd.DataFrame({"a": range(40), "n": [i % 3 for i in range(40)]}).to_csv(path, index=False)
    assert metrics_of(run(f"TRAIN MODEL a ON {{csv:{path}}} TARGET n;"))["task"] == "classification"
    assert metrics_of(run(f"TRAIN MODEL b ON {{csv:{path}}} TARGET n TYPE regression;"))["task"] == "regression"


def test_algorithm_that_cannot_do_the_inferred_task_fails_with_a_clear_message(classification_csv, regression_csv):
    assert "only does regression" in run_error(
        f"TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET label USING linear;"
    )
    assert "only does classification" in run_error(
        f"TRAIN MODEL a ON {{csv:{regression_csv}}} TARGET y USING logistic;"
    )


def test_missing_values_and_boolean_columns_are_handled(workdir):
    rows = []
    for i in range(60):
        rows.append(
            {
                "num": None if i % 7 == 0 else float(i),
                "cat": None if i % 5 == 0 else ("a" if i % 2 else "b"),
                "flag": i % 3 == 0,
                "ok": i % 2 == 0,
            }
        )
    path = workdir / "gaps.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    assert metrics_of(run(f"TRAIN MODEL g ON {{csv:{path}}} TARGET ok;"))["task"] == "classification"


def test_rows_with_an_empty_target_are_ignored_when_training(workdir):
    rows = [{"x": i, "y": (i % 2 if i % 4 else None)} for i in range(60)]
    path = workdir / "gaps.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    report = metrics_of(run(f"TRAIN MODEL g ON {{csv:{path}}} TARGET y TEST_SIZE 0;"))
    assert report["train_rows"] == 45


def test_missing_target_column_names_it(classification_csv):
    assert "nope" in run_error(f"TRAIN MODEL a ON {{csv:{classification_csv}}} TARGET nope;")


def test_test_scores_the_saved_model_on_other_data(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    report = metrics_of(run(f"TEST MODEL items ON {{csv:{classification_csv}}};"))
    assert report["task"] == "classification"
    assert report["test_rows"] == 80
    assert report["accuracy"] > 0.9


def test_test_with_where_scores_only_the_matching_rows(classification_csv):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    report = metrics_of(run(f'TEST MODEL items ON {{csv:{classification_csv}}} WHERE width > 30;'))
    assert 0 < report["test_rows"] < 80


def test_test_regression_model(regression_csv):
    run(f"TRAIN MODEL line ON {{csv:{regression_csv}}} TARGET y USING linear;")
    report = metrics_of(run(f"TEST MODEL line ON {{csv:{regression_csv}}};"))
    assert report["r2"] > 0.99


def test_predict_adds_a_prediction_column(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    unlabelled = workdir / "new.csv"
    pd.DataFrame(
        {"width": [45, 12], "weight": [30, 8], "color": ["red", "blue"]}
    ).to_csv(unlabelled, index=False)
    result = run(f"PREDICT MODEL items ON {{csv:{unlabelled}}};")
    assert list(result.columns) == ["width", "weight", "color", "predicted_label"]
    assert list(result["predicted_label"]) == ["big", "small"]


def test_predict_copes_with_a_category_never_seen_in_training(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    unseen = workdir / "new.csv"
    pd.DataFrame({"width": [45], "weight": [30], "color": ["green"]}).to_csv(unseen, index=False)
    assert len(run(f"PREDICT MODEL items ON {{csv:{unseen}}};")) == 1


def test_predict_where_filters_rows_and_keeps_the_rest_untouched(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    result = run(f'PREDICT MODEL items ON {{csv:{classification_csv}}} WHERE color == "red" AND width > 30;')
    assert len(result) == 40
    assert (result["color"] == "red").all()


def test_predict_into_writes_the_result(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    out = workdir / "scored.csv"
    run(f"PREDICT MODEL items ON {{csv:{classification_csv}}} INTO {{csv:{out}}};")
    written = pd.read_csv(out)
    assert len(written) == 80
    assert "predicted_label" in written.columns


def test_predict_into_json_round_trips(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    out = workdir / "scored.json"
    run(f"PREDICT MODEL items ON {{csv:{classification_csv}}} INTO {{json:{out}}};")
    assert len(pd.read_json(out)) == 80


def test_predict_reports_a_missing_feature_column(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    short = workdir / "short.csv"
    pd.DataFrame({"width": [1], "weight": [2]}).to_csv(short, index=False)
    message = run_error(f"PREDICT MODEL items ON {{csv:{short}}};")
    assert "color" in message


def test_test_and_predict_without_a_trained_model_say_so(classification_csv):
    for verb in ("TEST", "PREDICT"):
        message = run_error(f"{verb} MODEL ghost ON {{csv:{classification_csv}}};")
        assert "ghost" in message and "TRAIN MODEL ghost" in message


def test_training_again_replaces_the_saved_model(classification_csv, workdir):
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label USING knn;")
    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label USING decision_tree;")
    report = metrics_of(run(f"TEST MODEL items ON {{csv:{classification_csv}}};"))
    assert report["algorithm"] == "decision_tree"


# ------------------------------------------------------- other source types


def test_sqlite_source_and_destination(classification_csv, workdir):
    database = workdir / "shop.db"
    with sqlite3.connect(database) as connection:
        pd.read_csv(classification_csv).to_sql("items", connection, index=False)
    run(f"TRAIN MODEL s ON {{sqlite:{database}|items}} TARGET label;")
    run(f"PREDICT MODEL s ON {{sqlite:{database}|items}} INTO {{sqlite:{database}|scored}};")
    with sqlite3.connect(database) as connection:
        scored = pd.read_sql_query("SELECT * FROM scored", connection)
    assert len(scored) == 80 and "predicted_label" in scored.columns


def test_excel_source(classification_csv, workdir):
    path = workdir / "items.xlsx"
    pd.read_csv(classification_csv).to_excel(path, index=False)
    assert metrics_of(run(f"TRAIN MODEL x ON {{excel:{path}}} TARGET label;"))["accuracy"] > 0.9


# --------------------------------------------------------------- standalone


def run_standalone(code, directory):
    """Run `code` as its own Python process in `directory`, where the project
    is not importable, and return what it printed."""
    script = directory / "script.py"
    script.write_text(code + "\nprint(transformed_data.to_csv(index=False))\n", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    completed = subprocess.run(
        [sys.executable, str(script)],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def test_generated_scripts_do_not_need_the_project(classification_csv, workdir):
    train = compile_ok(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    test = compile_ok(f"TEST MODEL items ON {{csv:{classification_csv}}};")
    out = workdir / "scored.csv"
    predict = compile_ok(
        f"PREDICT MODEL items ON {{csv:{classification_csv}}} INTO {{csv:{out}}} WHERE width > 30;"
    )
    for code in (train, test, predict):
        assert "app" not in [
            part for line in code.splitlines() if line.startswith(("import ", "from ")) for part in line.split()
        ]

    # `app` really is unimportable from here, so success means standalone.
    probe = subprocess.run(
        [sys.executable, "-c", "import app"], cwd=workdir, capture_output=True,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )
    assert probe.returncode != 0

    assert "accuracy" in run_standalone(train, workdir)
    assert "accuracy" in run_standalone(test, workdir)
    assert "predicted_label" in run_standalone(predict, workdir)
    assert "predicted_label" in out.read_text(encoding="utf-8")


def test_a_model_trained_by_the_app_is_a_plain_sklearn_pipeline(classification_csv, workdir):
    import joblib

    run(f"TRAIN MODEL items ON {{csv:{classification_csv}}} TARGET label;")
    bundle = joblib.load(workdir / "models" / "items.joblib")
    assert set(bundle) == {"pipeline", "features", "target", "task", "algorithm"}
    assert type(bundle["pipeline"]).__module__.startswith("sklearn")
    assert bundle["target"] == "label" and sorted(bundle["features"]) == ["color", "weight", "width"]


# ------------------------------------------------------------- WHERE codegen


def test_where_mask_text():
    assert where_mask({"type": ">", "left": "age", "right": 30}) == "(data['age']) > (30)"
    assert where_mask({"type": "==", "left": "city", "right": '"Paris"'}) == "(data['city']) == ('Paris')"
    assert where_mask({"type": "<>", "left": "a", "right": 1}) == "(data['a']) != (1)"
    assert where_mask({"type": "==", "left": "[2]", "right": 1}) == "(data.iloc[:, 2]) == (1)"
    assert (
        where_mask({"type": "like", "left": "name", "right": '"A.*"'})
        == "data['name'].astype(str).str.match('A.*')"
    )
    assert where_mask({"type": "not", "operand": {"type": ">", "left": "a", "right": 1}}) == "~((data['a']) > (1))"

def test_where_mask_selects_the_same_rows_as_apply_filtering():
    from app.etl.helpers import apply_filtering

    data = pd.DataFrame(
        {"a": [1, 2, 3, 4, 5, 6], "b": [6, 5, 4, 3, 2, 1], "name": ["Al", "Bo", "Al", "Cy", "Bo", "Al"]}
    )
    trees = [
        {"type": ">", "left": "a", "right": 2},
        {"type": "and", "left": {"type": ">", "left": "a", "right": 1}, "right": {"type": "<", "left": "b", "right": 5}},
        {"type": "or", "left": {"type": "==", "left": "a", "right": 1}, "right": {"type": "==", "left": "name", "right": '"Cy"'}},
        {"type": "not", "operand": {"type": "==", "left": "name", "right": '"Al"'}},
        {"type": "like", "left": "name", "right": '"B.*"'},
        {"type": ">", "left": {"type": "+", "left": "a", "right": "b"}, "right": 6},
        {"type": "!=", "left": "[0]", "right": 3},
    ]
    for tree in trees:
        expected = apply_filtering(data, tree)
        got = data[eval(where_mask(tree), {"data": data})]
        assert list(got.index) == list(expected.index), tree


def test_build_ml_code_rejects_a_bad_model_name():
    with pytest.raises(MLCodegenError):
        build_ml_code("test", "bad name", ("csv", "a.csv"), [])
