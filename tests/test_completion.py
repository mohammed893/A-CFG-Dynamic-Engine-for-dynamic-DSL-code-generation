"""What the query editor suggests at the cursor."""

import sqlite3

import pytest

from app.compiler.lex import agg_functions, reserved
from app.etl.autoComplete.completion import complete
from app.etl.controllers import compile_to_python


def suggest(query):
    """Suggestions with the cursor at "^", or at the end."""
    cursor = query.index("^") if "^" in query else len(query)
    query = query.replace("^", "")
    start, items = complete(query, cursor)
    return query[start:cursor], [item.text for item in items]


@pytest.fixture
def people(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("name,age,unit price,order,سعر\na,1,2,3,4\n", encoding="utf-8")
    return str(path)


def test_statement_start():
    assert suggest("")[1] == [
        "SELECT", "INSERT INTO", "UPDATE", "DELETE FROM", "AREA",
        "TRAIN MODEL", "TEST MODEL", "PREDICT MODEL",
    ]
    assert suggest("se") == ("se", ["SELECT"])
    assert suggest("select * from {csv:a.csv};\nde") == ("de", ["DELETE FROM"])


def test_a_word_that_is_already_complete_offers_nothing():
    # otherwise Enter would replace it instead of starting a new line
    assert suggest("SELECT")[1] == []
    assert suggest("select * from")[1] == []


def test_source_types_then_files(tmp_path, people):
    assert "{csv:" in suggest("select * from ")[1]
    assert suggest("select * from {cs") == ("cs", ["csv:"])
    typed, items = suggest(f"select * from {{csv:{tmp_path}/pe")
    assert typed == f"{tmp_path}/pe" and items == [f"{people}}}"]


def test_column_names_come_from_the_file(people):
    query = f"select * from {{csv:{people}}} where "
    # names that need brackets get them; an Arabic one cannot be written
    assert suggest(query)[1] == ["name", "age", "[unit price]", "[order]", "NOT"]
    assert suggest(query + "ag") == ("ag", ["age"])
    assert suggest(query + "[uni") == ("[uni", ["[unit price]"])


def test_columns_before_from_is_typed_when_it_is_already_there(people):
    assert suggest(f"select na^ from {{csv:{people}}};")[1] == ["name"]


def test_alias_lists_only_that_sources_columns(tmp_path, people):
    other = tmp_path / "cities.csv"
    other.write_text("city,pop\n", encoding="utf-8")
    query = f"select * from {{csv:{people}}} a join {{csv:{other}}} as b on b."
    assert suggest(query)[1] == ["city", "pop"]
    assert suggest(query.replace(" on b.", " on "))[1][0] == "a.name"


def test_sqlite_columns(tmp_path):
    path = tmp_path / "d.db"
    with sqlite3.connect(path) as db:
        db.execute("create table t (alpha int, beta text)")
    assert suggest(f"select * from {{sqlite:{path}|t}} where al")[1] == ["alpha"]


def test_missing_or_half_typed_files_are_quiet():
    assert suggest("select * from {csv:no/such.csv} where na")[1] == []
    assert suggest("select * from {sqlite:no.db|t} where na")[1] == []


def test_earth_engine_datasets_bands_and_areas():
    typed, items = suggest("select * from {gee:p|ECM")
    assert typed == "ECM" and "ECMWF/ERA5_LAND/DAILY_AGGR" in items
    query = "AREA farm = CIRCLE((31,30),500);\nselect * from {gee:p|a/b|2024-01-01|2024-01-31|"
    assert suggest(query)[1][0] == "AREA(farm)"
    assert suggest(query + "AREA(f") == ("f", ["farm)"])
    source = "{gee:p|ECMWF/ERA5_LAND/DAILY_AGGR|2024-01-01|2024-01-31|31|30|1000}"
    assert "temperature_2m" in suggest(f"select tempe^ from {source};")[1]
    assert suggest(f"select * from {source} where lat")[1][0] == "latitude"


def test_area_shapes():
    assert suggest("area x = ")[1] == ["CIRCLE((", "(("]


@pytest.mark.parametrize(
    "query", ['select * from {csv:a} where name == "se', "/* sel", "/* a\nwhe"]
)
def test_nothing_inside_strings_and_comments(query):
    assert suggest(query)[1] == []


def test_every_keyword_offered_is_one_the_language_has(people):
    source = f"{{csv:{people}}}"
    prefixes = [
        "", "select ", "select name ", f"select * from {source} ",
        f"select * from {source} where ", f"select * from {source} where age > 1 ",
        f"select * from {source} order by age ", f"select * from {source} a join {source} b ",
        f"update {source} ", f"delete from {source} ", "insert ", "delete ",
    ]
    for prefix in prefixes:
        for item in complete(prefix, len(prefix))[1]:
            if item.kind == "keyword":
                # AREA and the model statements (TRAIN/TEST/PREDICT MODEL) are keywords
                    # of the language without being lexer reserved words.
                    assert set(item.text.split()) <= set(reserved) | {"AREA", "TRAIN", "TEST", "PREDICT", "MODEL"}, item.text
            if item.kind == "function":
                assert item.text.rstrip("(") in agg_functions


@pytest.mark.parametrize(
    "steps",
    [
        ["se", " * fr", " {S} wh", " age > 1 ", "a", " age < 9 ", "ord", " age ", "de", ";"],
        ["se", " na", " fr", " {S};"],
        ["de", " {S} wh", " age == 1;"],
    ],
)
def test_accepting_suggestions_builds_a_query_that_compiles(people, steps):
    """Type a few letters, take the first suggestion, carry on."""
    source = f"{{csv:{people}}}"
    query = ""
    for step in steps:
        query += step.replace("{S}", source)
        if query[-1] in "; ":
            continue
        start, items = complete(query, len(query))
        if items:
            query = query[:start] + items[0].text
    result = compile_to_python(query)
    assert result.is_success(), (query, result)


def test_model_statements_are_completed_step_by_step(tmp_path):
    path = tmp_path / "readings.csv"
    path.write_text("temperature,pressure\n1,2\n", encoding="utf-8")
    source = f"{{csv:{path}}} "
    assert suggest("TRAIN ")[1] == ["MODEL"]
    assert suggest("TRAIN MODEL m ")[1] == ["ON"]
    assert "{csv:" in suggest("TRAIN MODEL m ON ")[1]
    train = "TRAIN MODEL m ON " + source
    assert suggest(train)[1] == ["TARGET", "FEATURES", "USING", "TYPE", "TEST_SIZE", "WHERE"]
    assert suggest("PREDICT MODEL m ON " + source)[1] == ["INTO", "WHERE"]
    assert suggest("TEST MODEL m ON " + source)[1] == ["WHERE"]
    assert suggest(train + "TARGET ")[1] == ["temperature", "pressure"]
    assert suggest(train + "USING ")[1] == ["random_forest", "decision_tree", "knn", "linear", "logistic"]
    assert suggest(train + "TYPE ")[1] == ["classification", "regression"]
    # after WHERE the ordinary condition completion takes over
    assert suggest(train + "TARGET temperature WHERE ")[1][:2] == ["temperature", "pressure"]
