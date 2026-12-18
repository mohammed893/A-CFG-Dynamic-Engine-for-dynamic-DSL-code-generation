"""
Code generation for the TRAIN / TEST / PREDICT MODEL statements.

    TRAIN   MODEL name ON {src} TARGET col [FEATURES a, b] [USING algo]
                       [TYPE classification|regression] [TEST_SIZE 0.2] [WHERE ...];
    TEST    MODEL name ON {src} [WHERE ...];
    PREDICT MODEL name ON {src} [INTO {dst}] [WHERE ...];

Unlike INSERT/UPDATE/DELETE, whose generated code calls back into the
`app.etl` package, the scripts built here are STANDALONE: they import only
pandas, scikit-learn and joblib (plus sqlite3 from the standard library when
the data lives in SQLite). That is deliberate - a model script is something a
user will want to copy out of the Python view and run on another machine (a
server, a notebook, a scheduler) where QueryFlow is not installed. Nothing in
this module imports from app.etl, and the tests execute every generated
script in a clean namespace to prove it.

This module is pure string building: it has no dependency on PLY, the GUI,
pandas or scikit-learn, so the compiler can import it freely. Problems the
user can fix in the query (unknown algorithm, unsupported data source, a
missing TARGET ...) are raised as MLCodegenError; app.compiler.yacc turns
them into a ParserError that points at the statement.

Generated scripts follow the same contract as every other statement:
`execute_python_code` reads the `transformed_data` variable, so TRAIN and
TEST show their metrics in the results table and PREDICT shows the input
rows with the predictions added.
"""

import re

# Data sources the model statements can read, and PREDICT ... INTO can write.
# Anything else (MSSQL, Earth Engine, images, video) needs `app.etl`, which a
# standalone script must not depend on.
SUPPORTED_SOURCES = ("csv", "excel", "json", "xml", "html", "sqlite")

ALGORITHMS = ("random_forest", "decision_tree", "knn", "linear", "logistic")
DEFAULT_ALGORITHM = "random_forest"
TASKS = ("classification", "regression")

MODELS_DIRECTORY = "models"
RANDOM_STATE = 42
DEFAULT_TEST_SIZE = 0.2

# algorithm -> (classifier, regressor) as "module:Class". None = not available.
_ESTIMATORS = {
    "random_forest": (
        "sklearn.ensemble:RandomForestClassifier",
        "sklearn.ensemble:RandomForestRegressor",
    ),
    "decision_tree": (
        "sklearn.tree:DecisionTreeClassifier",
        "sklearn.tree:DecisionTreeRegressor",
    ),
    "knn": (
        "sklearn.neighbors:KNeighborsClassifier",
        "sklearn.neighbors:KNeighborsRegressor",
    ),
    "linear": (None, "sklearn.linear_model:LinearRegression"),
    "logistic": ("sklearn.linear_model:LogisticRegression", None),
}

# Distance/gradient based estimators need their numeric inputs on one scale;
# tree models do not, so they are left unscaled.
_NEEDS_SCALING = {"knn", "linear", "logistic"}

# Keyword arguments each estimator is built with.
_ESTIMATOR_ARGUMENTS = {
    "random_forest": "random_state=RANDOM_STATE",
    "decision_tree": "random_state=RANDOM_STATE",
    "logistic": "max_iter=1000",
}

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Options TRAIN MODEL accepts (TEST MODEL takes none; PREDICT MODEL takes INTO).
_TRAIN_OPTIONS = {"target", "features", "using", "type", "test_size"}


class MLCodegenError(ValueError):
    """A mistake in a TRAIN/TEST/PREDICT statement the user can correct."""


# ---------------------------------------------------------------- entry point


def build_ml_code(verb, model_name, datasource, options, where_tree=None):
    """Return the standalone Python script for one model statement.

    verb:       "train", "test" or "predict".
    model_name: the identifier after MODEL.
    datasource: (type, path) of the ON {...} source, already split by
                app.core.query_utils.parse_datasource.
    options:    the parsed option list, [(keyword, [values]), ...]; INTO is
                ("into", (type, path)).
    where_tree: the WHERE condition tree the grammar built, or None.
    """
    if not _IDENTIFIER.match(model_name):
        raise MLCodegenError(f"'{model_name}' is not a valid model name.")

    settings = _read_options(verb, options)
    source_type, source_path = _check_source(datasource, "read")
    load_lines = _loader(source_type, source_path)
    where_lines = _where_lines(where_tree)

    if verb == "train":
        return _train_script(model_name, settings, load_lines, where_lines)
    if verb == "test":
        return _test_script(model_name, load_lines, where_lines)
    if verb == "predict":
        destination = settings.get("into")
        writer = None
        if destination is not None:
            writer = _writer(*_check_source(destination, "write"))
        return _predict_script(model_name, load_lines, where_lines, writer)
    raise MLCodegenError(f"Unknown model statement '{verb}'.")


# -------------------------------------------------------------------- options


def _single(keyword, values):
    if len(values) != 1:
        raise MLCodegenError(f"{keyword.upper()} takes exactly one value.")
    return values[0]


def _name_value(keyword, values):
    value = _single(keyword, values)
    if not isinstance(value, str):
        raise MLCodegenError(f"{keyword.upper()} expects a name, not {value!r}.")
    return value


def _read_options(verb, options):
    """Validate the option list for `verb` and return it as a dict."""
    allowed = {
        "train": _TRAIN_OPTIONS,
        "test": set(),
        "predict": {"into"},
    }[verb]
    settings = {}
    for keyword, values in options:
        keyword = keyword.lower()
        if keyword not in allowed:
            expected = ", ".join(k.upper() for k in sorted(allowed)) or "none"
            raise MLCodegenError(
                f"{keyword.upper()} is not an option of {verb.upper()} MODEL "
                f"(options: {expected})."
            )
        if keyword in settings:
            raise MLCodegenError(f"{keyword.upper()} is given twice.")
        if keyword == "into":
            settings[keyword] = values
        elif keyword == "features":
            if not all(isinstance(v, str) for v in values):
                raise MLCodegenError("FEATURES expects a list of column names.")
            settings[keyword] = list(values)
        elif keyword == "test_size":
            value = _single(keyword, values)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise MLCodegenError("TEST_SIZE expects a number such as 0.2.")
            if not 0 <= value < 1:
                raise MLCodegenError("TEST_SIZE must be at least 0 and less than 1.")
            settings[keyword] = float(value)
        else:  # target, using, type
            settings[keyword] = _name_value(keyword, values)

    if verb == "train":
        if "target" not in settings:
            raise MLCodegenError("TRAIN MODEL needs a TARGET column, e.g. TARGET price.")
        if settings["target"] in settings.get("features", []):
            raise MLCodegenError(
                f"TARGET {settings['target']!r} is also listed in FEATURES; "
                "a model cannot learn from the answer it has to predict."
            )
        algorithm = settings.setdefault("using", DEFAULT_ALGORITHM).lower()
        if algorithm not in ALGORITHMS:
            raise MLCodegenError(
                f"Unknown algorithm '{algorithm}'. Use one of: {', '.join(ALGORITHMS)}."
            )
        settings["using"] = algorithm
        if "type" in settings:
            task = settings["type"].lower()
            if task not in TASKS:
                raise MLCodegenError(
                    f"TYPE must be one of: {', '.join(TASKS)} (got '{settings['type']}')."
                )
            settings["type"] = task
            if _ESTIMATORS[algorithm][TASKS.index(task)] is None:
                raise MLCodegenError(
                    f"The '{algorithm}' algorithm cannot do {task}. "
                    + _algorithm_hint(algorithm)
                )
        settings.setdefault("test_size", DEFAULT_TEST_SIZE)
    return settings


def _algorithm_hint(algorithm):
    if algorithm == "linear":
        return "Use 'logistic' (or another algorithm) for classification."
    if algorithm == "logistic":
        return "Use 'linear' (or another algorithm) for regression."
    return ""


# --------------------------------------------------------------- data sources


def _check_source(datasource, direction):
    source_type, source_path = datasource
    source_type = source_type.lower()
    if source_type not in SUPPORTED_SOURCES:
        raise MLCodegenError(
            f"A {source_type!r} data source cannot be {'read' if direction == 'read' else 'written'} "
            f"by model statements. Supported: {', '.join(SUPPORTED_SOURCES)}."
        )
    if source_type == "sqlite":
        _split_sqlite(source_path)  # validates
    return source_type, source_path


def _split_sqlite(path):
    """'db_file|table' -> (db_file, table); the table is quoted into SQL."""
    if "|" not in path:
        raise MLCodegenError("A sqlite source must be written {sqlite:file.db|table}.")
    database, table = path.rsplit("|", 1)
    table = table.strip()
    parts = table.split(".")
    if not database.strip() or not all(_IDENTIFIER.match(part) for part in parts):
        raise MLCodegenError(
            f"Invalid sqlite table name {table!r}: use letters, digits and "
            "underscores only (optionally as schema.table)."
        )
    return database.strip(), table


def _loader(source_type, path):
    """Lines that assign the source's table to `data`."""
    if source_type == "csv":
        return [f"data = pd.read_csv({path!r})"]
    if source_type == "excel":
        return [f"data = pd.read_excel({path!r})"]
    if source_type == "json":
        return [f"data = pd.read_json({path!r})"]
    if source_type == "xml":
        return [f"data = pd.read_xml({path!r})"]
    if source_type == "html":
        # "{html:page.html|2}" picks the 2nd table of the page; default is the 1st.
        file_path, _, number = path.partition("|")
        index = int(number) - 1 if number.strip().isdigit() else 0
        return [f"data = pd.read_html({file_path.strip()!r})[{index}]"]
    database, table = _split_sqlite(path)
    quoted = ".".join(f'"{part}"' for part in table.split("."))
    return [
        f"connection = sqlite3.connect({database!r})",
        "try:",
        f"    data = pd.read_sql_query({'SELECT * FROM ' + quoted!r}, connection)",
        "finally:",
        "    connection.close()",
    ]


def _writer(source_type, path):
    """Lines that write the DataFrame `result` to a destination."""
    if source_type == "csv":
        return [f"result.to_csv({path!r}, index=False)"]
    if source_type == "excel":
        return [f"result.to_excel({path!r}, index=False)"]
    if source_type == "json":
        return [f"result.to_json({path!r})"]
    if source_type == "xml":
        return [f"result.to_xml({path!r}, index=False)"]
    if source_type == "html":
        return [f"result.to_html({path.partition('|')[0].strip()!r}, index=False)"]
    database, table = _split_sqlite(path)
    return [
        f"connection = sqlite3.connect({database!r})",
        "try:",
        f"    result.to_sql({table!r}, connection, if_exists='append', index=False)",
        "finally:",
        "    connection.close()",
    ]


def _uses_sqlite(*line_groups):
    return any("sqlite3." in line for lines in line_groups if lines for line in lines)


# ---------------------------------------------------------------------- WHERE

_COMPARISONS = {
    "==": "==",
    "!=": "!=",
    "<>": "!=",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}
_ARITHMETIC = ("+", "-", "*", "/", "%")


def where_mask(tree):
    """Turn the parser's WHERE tree into a pandas boolean-mask expression
    over a DataFrame called `data`. Mirrors app.etl.helpers.apply_filtering
    (the same operators and the same leaf rules: a double-quoted token is a
    string, "[N]" is a column position, any other string is a column name)
    but compiles to plain pandas instead of calling it."""
    kind = tree["type"]
    if kind in ("and", "or"):
        joiner = "&" if kind == "and" else "|"
        return f"({where_mask(tree['left'])}) {joiner} ({where_mask(tree['right'])})"
    if kind == "not":
        return f"~({where_mask(tree['operand'])})"
    if kind == "like":
        # apply_filtering uses re.match on str(value); Series.str.match is the
        # same anchored-at-start match.
        return f"{_operand(tree['left'])}.astype(str).str.match({_operand(tree['right'])})"
    if kind in _COMPARISONS:
        return f"({_operand(tree['left'])}) {_COMPARISONS[kind]} ({_operand(tree['right'])})"
    raise MLCodegenError(f"Unsupported operator {kind!r} in WHERE.")


def _operand(node):
    if isinstance(node, dict):
        if node["type"] not in _ARITHMETIC:
            raise MLCodegenError(f"Unsupported operator {node['type']!r} in WHERE.")
        return f"({_operand(node['left'])} {node['type']} {_operand(node['right'])})"
    if isinstance(node, str):
        if len(node) >= 2 and node.startswith('"') and node.endswith('"'):
            return repr(node[1:-1])
        if node.startswith("[") and node.endswith("]") and node[1:-1].isdigit():
            return f"data.iloc[:, {int(node[1:-1])}]"
        return f"data[{node!r}]"
    return repr(node)


def _where_lines(tree):
    if not tree:
        return []
    return [f"data = data[{where_mask(tree)}]"]


# ------------------------------------------------------------ shared snippets

_METRIC_HELPERS = [
    "def score(task, actual, predicted):",
    '    """Metrics on rows the model has not seen (or the training rows when TEST_SIZE is 0)."""',
    '    if task == "classification":',
    "        return {",
    '            "accuracy": metrics.accuracy_score(actual, predicted),',
    '            "precision": metrics.precision_score(actual, predicted, average="weighted", zero_division=0),',
    '            "recall": metrics.recall_score(actual, predicted, average="weighted", zero_division=0),',
    '            "f1": metrics.f1_score(actual, predicted, average="weighted", zero_division=0),',
    "        }",
    "    return {",
    '        "r2": metrics.r2_score(actual, predicted),',
    '        "mae": metrics.mean_absolute_error(actual, predicted),',
    '        "rmse": metrics.mean_squared_error(actual, predicted) ** 0.5,',
    "    }",
]

_RESULT_TABLE = [
    "transformed_data = pd.DataFrame(",
    '    {"metric": list(report), "value": list(report.values())}',
    ")",
]


def _import_block(*extra):
    return ["import pandas as pd", *extra]


def _model_path(name):
    return f"MODEL_PATH = Path({MODELS_DIRECTORY!r}) / {name + '.joblib'!r}"


def _load_model_lines(name):
    return [
        _model_path(name),
        "if not MODEL_PATH.exists():",
        "    raise FileNotFoundError(",
        f'        f"No trained model at {{MODEL_PATH}}. Run TRAIN MODEL {name} first."',
        "    )",
        "# joblib files can run code when loaded: only load models you trained yourself.",
        "bundle = joblib.load(MODEL_PATH)",
        'model, features, target, task = bundle["pipeline"], bundle["features"], bundle["target"], bundle["task"]',
    ]


def _require_columns(columns_expression, where):
    return [
        f"missing = [column for column in {columns_expression} if column not in data.columns]",
        "if missing:",
        f'    raise KeyError(f"{where} is missing column(s): {{missing}}")',
    ]


# ---------------------------------------------------------------------- TRAIN


def _estimator_imports(algorithm, task):
    """`from module import Class` lines for the estimator(s) that may be used."""
    lines = []
    for index, cls in enumerate(_ESTIMATORS[algorithm]):
        if cls and (task is None or TASKS.index(task) == index):
            module, name = cls.split(":")
            lines.append(f"from {module} import {name}")
    return lines


def _estimator_lines(algorithm, task):
    """Lines that assign `estimator`; `task` is known now (TYPE given) or None
    (decided when the script runs, from the TARGET column)."""
    classifier, regressor = (
        cls.split(":")[1] if cls else None for cls in _ESTIMATORS[algorithm]
    )
    arguments = _ESTIMATOR_ARGUMENTS.get(algorithm, "")
    if task == "classification":
        return [f"estimator = {classifier}({arguments})"]
    if task == "regression":
        return [f"estimator = {regressor}({arguments})"]
    if classifier and regressor:
        return [
            'if TASK == "classification":',
            f"    estimator = {classifier}({arguments})",
            "else:",
            f"    estimator = {regressor}({arguments})",
        ]
    if classifier:
        return [
            'if TASK != "classification":',
            f'    raise ValueError("{algorithm} only does classification, but the TARGET column '
            'looks numeric. Add TYPE classification or pick another algorithm.")',
            f"estimator = {classifier}({arguments})",
        ]
    return [
        'if TASK != "regression":',
        f'    raise ValueError("{algorithm} only does regression, but the TARGET column '
        'looks like categories. Pick another algorithm.")',
        f"estimator = {regressor}({arguments})",
    ]


def _train_script(name, settings, load_lines, where_lines):
    algorithm = settings["using"]
    task = settings.get("type")
    features = settings.get("features")
    scaling = algorithm in _NEEDS_SCALING

    lines = _import_block(
        "from pathlib import Path",
        *(["import sqlite3"] if _uses_sqlite(load_lines) else []),
        "import joblib",
        "from sklearn import metrics",
        "from sklearn.compose import ColumnTransformer",
        "from sklearn.impute import SimpleImputer",
        "from sklearn.model_selection import train_test_split",
        "from sklearn.pipeline import Pipeline",
        f"from sklearn.preprocessing import OneHotEncoder{', StandardScaler' if scaling else ''}",
        *_estimator_imports(algorithm, task),
    )
    lines += [
        "",
        f"# TRAIN MODEL {name}",
        _model_path(name),
        f"TARGET = {settings['target']!r}",
        f"FEATURES = {features!r}  # None means every column except TARGET",
        f"ALGORITHM = {algorithm!r}",
        f"TASK = {task!r}  # None means: decide from the TARGET column",
        f"TEST_SIZE = {settings['test_size']!r}",
        f"RANDOM_STATE = {RANDOM_STATE}",
        "",
        *_METRIC_HELPERS,
        "",
        *load_lines,
        *where_lines,
        *_require_columns("[TARGET, *(FEATURES or [])]", "The data"),
        "data = data.dropna(subset=[TARGET])",
        "if data.empty:",
        '    raise ValueError("No rows are left to train on after removing rows with an empty TARGET.")',
        "features = FEATURES or [column for column in data.columns if column != TARGET]",
        "X, y = data[features], data[TARGET]",
        "",
        "# Classification for categories, booleans and integers with few distinct values.",
        "if TASK is None:",
        "    is_category = (",
        "        not pd.api.types.is_numeric_dtype(y)",
        "        or pd.api.types.is_bool_dtype(y)",
        "        or (pd.api.types.is_integer_dtype(y) and y.nunique() <= 10)",
        "    )",
        '    TASK = "classification" if is_category else "regression"',
        "",
        *_estimator_lines(algorithm, task),
        "",
        'numeric = X.select_dtypes(include="number").columns.tolist()',
        "categorical = [column for column in features if column not in numeric]",
        "numeric_steps = [",
        '    ("impute", SimpleImputer(strategy="median")),',
        *(['    ("scale", StandardScaler()),'] if scaling else []),
        "]",
        "preprocess = ColumnTransformer(",
        "    [",
        '        ("numeric", Pipeline(numeric_steps), numeric),',
        "        (",
        '            "categorical",',
        "            Pipeline(",
        "                [",
        '                    ("impute", SimpleImputer(strategy="most_frequent")),',
        '                    ("onehot", OneHotEncoder(handle_unknown="ignore")),',
        "                ]",
        "            ),",
        "            categorical,",
        "        ),",
        "    ]",
        ")",
        'model = Pipeline([("preprocess", preprocess), ("estimator", estimator)])',
        "",
        "if TEST_SIZE > 0:",
        "    # Keep class proportions the same in both parts when every class has 2+ rows.",
        '    can_stratify = TASK == "classification" and y.value_counts().min() >= 2',
        "    X_train, X_test, y_train, y_test = train_test_split(",
        "        X,",
        "        y,",
        "        test_size=TEST_SIZE,",
        "        random_state=RANDOM_STATE,",
        "        stratify=y if can_stratify else None,",
        "    )",
        "else:",
        "    X_train, X_test, y_train, y_test = X, X, y, y",
        "model.fit(X_train, y_train)",
        "scores = score(TASK, y_test, model.predict(X_test))",
        "",
        "MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)",
        "joblib.dump(",
        "    {",
        '        "pipeline": model,',
        '        "features": features,',
        '        "target": TARGET,',
        '        "task": TASK,',
        '        "algorithm": ALGORITHM,',
        "    },",
        "    MODEL_PATH,",
        ")",
        "",
        "report = {",
        '    "model": str(MODEL_PATH),',
        '    "algorithm": ALGORITHM,',
        '    "task": TASK,',
        '    "target": TARGET,',
        '    "features": len(features),',
        '    "train_rows": len(X_train),',
        '    "test_rows": len(X_test) if TEST_SIZE > 0 else 0,',
        '    "evaluated_on": "held-out rows" if TEST_SIZE > 0 else "training rows",',
        "    **scores,",
        "}",
        *_RESULT_TABLE,
    ]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------- TEST


def _test_script(name, load_lines, where_lines):
    lines = [
        "import pandas as pd",
        "from pathlib import Path",
        *(["import sqlite3"] if _uses_sqlite(load_lines) else []),
        "import joblib",
        "from sklearn import metrics",
        "",
        f"# TEST MODEL {name}",
        *_METRIC_HELPERS,
        "",
        *_load_model_lines(name),
        *load_lines,
        *where_lines,
        *_require_columns("[*features, target]", "The test data"),
        "data = data.dropna(subset=[target])",
        "if data.empty:",
        '    raise ValueError("No labelled rows to test on (TARGET is empty in every row).")',
        "scores = score(task, data[target], model.predict(data[features]))",
        "",
        "report = {",
        '    "model": str(MODEL_PATH),',
        '    "algorithm": bundle.get("algorithm"),',
        '    "task": task,',
        '    "target": target,',
        '    "test_rows": len(data),',
        "    **scores,",
        "}",
        *_RESULT_TABLE,
    ]
    return "\n".join(lines) + "\n"


# -------------------------------------------------------------------- PREDICT


def _predict_script(name, load_lines, where_lines, writer_lines):
    lines = [
        "import pandas as pd",
        "from pathlib import Path",
        *(["import sqlite3"] if _uses_sqlite(load_lines, writer_lines) else []),
        "import joblib",
        "",
        f"# PREDICT MODEL {name}",
        *_load_model_lines(name),
        *load_lines,
        *where_lines,
        *_require_columns("features", "The data"),
        "",
        "# The prediction goes in a new column; the target itself is not needed here.",
        "result = data.copy()",
        'result[f"predicted_{target}"] = model.predict(data[features])',
        *(["", *writer_lines] if writer_lines else []),
        "transformed_data = result",
    ]
    return "\n".join(lines) + "\n"
