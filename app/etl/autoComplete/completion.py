"""
What to suggest at the cursor of the query editor.

Pure logic, no GUI: complete(query, cursor) looks at the text before the
cursor and returns where the word being typed starts and what could replace
it. The rules follow app/compiler/yacc.py, so that accepting a suggestion
does not produce a syntax error.

This replaces autocomplete_engine.AutocompleteEngine for the editor: that
one was written for an earlier datasource syntax
({project|start|end|lon|lat|scale|dataset}).
"""

import functools
import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass

import pandas as pd

from app.compiler.lex import agg_functions, reserved
from app.etl.autoComplete.metadat_provider import MetadataProvider

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Completion:
    text: str  # replaces the word being typed
    label: str  # what the list shows
    kind: str  # keyword, function, column, source, area, dataset, file


MAX_RESULTS = 50

#: type prefix -> file extensions offered while typing the path
FILE_SOURCES = {
    "csv": (".csv",),
    "json": (".json",),
    "xml": (".xml",),
    "excel": (".xlsx", ".xls"),
    "html": (".html", ".htm"),
    "sqlite": (".db", ".sqlite", ".sqlite3"),
    "video": (".mp4", ".avi", ".mov", ".mkv"),
    "images": (),
}
SOURCE_TYPES = ["csv", "gee", "excel", "json", "sqlite", "xml", "html", "mssql", "images", "video"]

GEE_DATASETS = [
    "ECMWF/ERA5_LAND/DAILY_AGGR",
    "ECMWF/ERA5/DAILY",
    "COPERNICUS/S2_SR_HARMONIZED",
    "LANDSAT/LC08/C02/T1_L2",
    "NASA/SMAP/SPL3SMP_E/006",
    "NASA/SMAP/SPL3SMP_E/005",
    "UCSB-CHG/CHIRPS/DAILY",
]

#: columns every Earth Engine result has, beside the dataset's bands
GEE_COLUMNS = ["date", "time", "longitude", "latitude", "id"]

# Band lists for the datasets above, from the metadata provider's tables.
_GEE_BANDS = {
    "ERA5_LAND": "ERA5_LAND",
    "ECMWF/ERA5/": "ERA5",
    "COPERNICUS/S2": "SENTINEL2",
    "LANDSAT/": "LANDSAT",
    "CHIRPS": "CHIRPS",
}

_STATEMENT_STARTS = [
    "SELECT",
    "INSERT INTO",
    "UPDATE",
    "DELETE FROM",
    "AREA",
    "TRAIN MODEL",
    "TEST MODEL",
    "PREDICT MODEL",
]
_MODEL_OPTIONS = {
    "TRAIN": ["TARGET", "FEATURES", "USING", "TYPE", "TEST_SIZE", "WHERE"],
    "TEST": ["WHERE"],
    "PREDICT": ["INTO", "WHERE"],
}
_ALGORITHMS = ["random_forest", "decision_tree", "knn", "linear", "logistic"]
_JOINS = ["INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL OUTER JOIN"]
_TAIL_CLAUSES = ["ORDER BY", "LIMIT", "TAIL"]

_STRING_OR_COMMENT = re.compile(r'/\*.*?(\*/|$)|"[^"\n]*("|$)', re.DOTALL | re.MULTILINE)
_SOURCE = re.compile(r"\{\s*(\w+)\s*:([^{}]*)\}")
_WORD = re.compile(r"\[?[^\W\d]\w*$|\[$")


def complete(query: str, cursor: int):
    """(start, completions) for the cursor position: each completion replaces
    query[start:cursor]."""
    before = query[:cursor]
    # Strings and comments hide whatever is inside them.
    masked = _STRING_OR_COMMENT.sub(lambda m: _mask(m, before), before)
    if masked is None or "\0" in masked[-1:]:
        return cursor, []

    brace = masked.rfind("{")
    if brace > masked.rfind("}"):
        start, items = _in_source(query, before[brace + 1 :], brace + 1, cursor)
    else:
        start, items = _in_query(query, masked, cursor)

    typed = query[start:cursor]
    items = _matching(items, typed)
    # Nothing left to complete: do not offer what is already there, or Enter
    # would replace it instead of starting a new line.
    if any(item.text == typed or item.text.lower() == typed.lower() for item in items):
        return cursor, []
    return start, items[:MAX_RESULTS]


def _mask(match, before):
    text = match.group(0)
    closed = (
        text.endswith("*/") and len(text) >= 4
        if text.startswith("/*")
        else text.endswith('"') and len(text) >= 2
    )
    if match.end() == len(before) and not closed:
        return "\0" * len(text)  # the cursor is inside it
    return "_" * len(text) if text.startswith('"') else " " * len(text)


def _matching(items, typed):
    needle = typed.lstrip("[").lower()
    starts, contains, seen = [], [], set()
    for item in items:
        if item.text in seen:
            continue
        seen.add(item.text)
        key = item.text.lstrip("[{").lower()
        if key.startswith(needle) or item.text.lower().startswith(typed.lower()):
            starts.append(item)
        elif len(needle) >= 2 and item.kind in ("column", "dataset", "file") and needle in key:
            contains.append(item)
    return starts + contains


# ----- inside {type:...} ---------------------------------------------------


def _in_source(query, content, offset, cursor):
    """Completions inside an unclosed datasource; `offset` is where its
    content starts."""
    if ":" not in content:
        start = offset + len(content) - len(content.lstrip())
        return start, [Completion(f"{name}:", f"{name}:", "source") for name in SOURCE_TYPES]

    source_type, path = content.split(":", 1)
    source_type = source_type.strip().lower()
    path_start = offset + content.index(":") + 1

    if source_type in ("gee", "google_earth_engine"):
        return _in_gee(query, path, path_start, cursor)
    if source_type in FILE_SOURCES and "|" not in path:
        return path_start, _files(path, FILE_SOURCES[source_type], source_type)
    return cursor, []


def _in_gee(query, path, path_start, cursor):
    area = re.search(r"\|\s*AREA\s*\(\s*(\w*)$", path, re.IGNORECASE)
    if area:
        names = _area_names(query)
        return cursor - len(area.group(1)), [
            Completion(f"{name})", name, "area") for name in names
        ]

    fields = path.split("|")
    current = fields[-1]
    if len(fields) == 2:  # the dataset, or a [list] of them
        typed = re.split(r"[\[,]", current)[-1].lstrip()
        return cursor - len(typed), [Completion(d, d, "dataset") for d in GEE_DATASETS]
    if len(fields) == 5:  # longitude, or an area instead of a point
        typed = current.lstrip()
        items = [Completion(f"AREA({name})", f"AREA({name})", "area") for name in _area_names(query)]
        items.append(Completion("AREA((", "AREA((lon,lat),...)", "area"))
        return cursor - len(typed), items
    return cursor, []


def _area_names(query):
    visible = re.sub(r"/\*.*?\*/", " ", query, flags=re.DOTALL)
    return list(dict.fromkeys(re.findall(r"\b(?i:area)\s+([A-Za-z_]\w*)\s*=", visible)))


def _files(typed, extensions, source_type):
    folder, tail = os.path.split(typed)
    prefix = typed[: len(typed) - len(tail)]  # keeps the separators as typed
    try:
        with os.scandir(os.path.expanduser(folder) or ".") as entries:
            listing = sorted(entries, key=lambda e: e.name.lower())
    except OSError:
        return []
    items = []
    for entry in listing:
        if entry.name.startswith((".", "__")) or any(c in entry.name for c in "{}|"):
            continue
        path = prefix + entry.name
        if entry.is_dir():
            if source_type == "images":
                items.append(Completion(path + "}", entry.name, "file"))
            else:
                items.append(Completion(path + "/", entry.name + "/", "file"))
        elif entry.name.lower().endswith(extensions) and extensions:
            # a database still needs "|table" after the file name
            closing = "|" if source_type == "sqlite" else "}"
            items.append(Completion(path + closing, entry.name, "file"))
    return items


# ----- the query itself -----------------------------------------------------


def _keywords(*words):
    return [Completion(word, word, "keyword") for word in words]


def _sources():
    return [Completion("{%s:" % name, "{%s:...}" % name, "source") for name in SOURCE_TYPES]


def _functions():
    return [Completion(f"{name}(", f"{name}( )", "function") for name in agg_functions]


def _in_query(query, masked, cursor):
    word = _WORD.search(masked)
    typed = word.group(0) if word else ""
    start = cursor - len(typed)
    head = masked[: len(masked) - len(typed)]

    # "alias." - only that source's columns
    alias = re.search(r"([A-Za-z_]\w*)\.$", head)
    if alias:
        return start, _columns(query, alias.group(1))

    # Sources become a single token, so nothing inside them looks like SQL.
    flat = _SOURCE.sub(" \x01 ", head)
    statement = flat.rsplit(";", 1)[-1]
    tokens = re.findall(r"\x01|[^\W\d]\w*|\[[^\]]*\]|\d+(?:\.\d+)?|==|!=|<>|<=|>=|\S", statement)
    upper = [t.upper() for t in tokens]
    last = upper[-1] if upper else ""

    # TRAIN/TEST/PREDICT MODEL name ON {source} options ... (a WHERE hands over
    # to the ordinary condition completion below)
    if upper and upper[0] in _MODEL_OPTIONS and "WHERE" not in upper:
        return start, _in_model_statement(query, upper)

    clauses = ("SELECT", "FROM", "INTO", "WHERE", "GROUP", "ORDER", "LIMIT", "TAIL",
               "JOIN", "ON", "UPDATE", "SET", "DELETE", "INSERT", "VALUES", "AREA")
    at = max((i for i, t in enumerate(upper) if t in clauses), default=None)
    if at is None:
        return start, _keywords(*_STATEMENT_STARTS)
    clause = upper[at]
    rest = upper[at + 1 :]

    if clause == "AREA":
        if last != "=":
            return start, []
        return start, [
            Completion("CIRCLE((", "CIRCLE((lon,lat), radius_m)", "area"),
            Completion("((", "((lon,lat),(lon,lat),(lon,lat))", "area"),
        ]

    if clause == "SELECT":
        if not rest or last in (",", "DISTINCT", "(", "+", "-", "/"):
            items = _columns(query) + _functions()
            if not rest:
                items = [Completion("*", "*", "column")] + items + _keywords("DISTINCT")
            elif last == "DISTINCT":
                items = [Completion("*", "*", "column")] + items
            elif last == "(":
                items = _columns(query)
            return start, items
        return start, _keywords("FROM", "INTO", "AS")

    if clause in ("FROM", "INTO", "JOIN", "UPDATE"):
        if not rest:
            return start, _sources()
        if clause == "INTO" and upper[at - 1 : at] == ["INSERT"]:
            return start, _keywords("VALUES") if last in ("\x01", ")") else _columns(query)
        if clause == "INTO":
            return start, _keywords("FROM")
        if clause == "UPDATE":
            return start, _keywords("SET")
        if "AS" == last:
            return start, []
        if clause == "JOIN":
            return start, _keywords("ON", "AS")
        if "DELETE" in upper:
            return start, _keywords("WHERE")
        following = ["WHERE", *_JOINS, "GROUP BY", *_TAIL_CLAUSES]
        return start, _keywords(*following, *(["AS"] if rest == ["\x01"] else []))

    if clause in ("WHERE", "ON"):
        if not rest or last in ("AND", "OR", "NOT", "(", "==", "=", "!=", "<>", "<", ">", "<=", ">=",
                                "+", "-", "*", "/", "%"):
            negation = _keywords("NOT") if clause == "WHERE" else []
            return start, _columns(query, qualified=clause == "ON") + negation
        if clause == "ON":
            operands = rest[_last_index(rest, ("AND", "OR")) + 1 :]
            if "=" not in operands and "==" not in operands:
                return start, []
            return start, _keywords("AND", "OR", "WHERE", *_JOINS, "GROUP BY", *_TAIL_CLAUSES)
        return start, _keywords("AND", "OR", "LIKE", "GROUP BY", *_TAIL_CLAUSES)

    if clause in ("GROUP", "ORDER"):
        if not rest:
            return start, _keywords("BY")
        if last in ("BY", ",", "("):
            functions = _functions() if clause == "ORDER" and last != "(" else []
            return start, _columns(query) + functions
        if clause == "GROUP":
            return start, _keywords(*_TAIL_CLAUSES)
        if last in ("ASC", "DESC"):
            return start, _keywords("LIMIT", "TAIL")
        return start, _keywords("ASC", "DESC", "LIMIT", "TAIL")

    if clause == "SET":
        if not rest or last in (",",):
            return start, _columns(query)
        if last == "=":
            return start, []
        return start, _keywords("WHERE")

    if clause == "DELETE":
        return start, _keywords("FROM")
    if clause == "INSERT":
        return start, _keywords("INTO")
    return start, []


def _in_model_statement(query, upper):
    verb, last = upper[0], upper[-1]
    if len(upper) == 1:
        return _keywords("MODEL")
    if len(upper) == 3:  # verb MODEL name
        return _keywords("ON")
    if last in ("ON", "INTO"):
        return _sources()
    if last in ("TARGET", "FEATURES", ","):
        return _columns(query)
    if last == "USING":
        return [Completion(name, name, "keyword") for name in _ALGORITHMS]
    if last == "TYPE":
        return _keywords("classification", "regression")
    if "\x01" in upper:
        return _keywords(*_MODEL_OPTIONS[verb])
    return []


def _last_index(items, values):
    return max((i for i, item in enumerate(items) if item in values), default=-1)


# ----- column names ---------------------------------------------------------


def _column_text(name: str):
    """How a column is written in a query, or None if it cannot be."""
    if re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII):
        taken = name.upper() in reserved or name.lower() in agg_functions
        return f"[{name}]" if taken else name
    if re.fullmatch(r"[A-Za-z_][ A-Za-z0-9_]*", name):
        return f"[{name}]"
    return None


def _columns(query, alias=None, qualified=False):
    """Columns of the datasources the query mentions; only `alias`'s if given."""
    sources = re.findall(
        r"\{\s*(\w+)\s*:([^{}]*)\}(?:\s+(?i:as)\s+(\w+)|\s+(\w+))?", query
    )
    items = []
    for source_type, path, explicit, implicit in sources:
        name = explicit or (implicit if implicit.upper() not in reserved else "")
        if alias and name != alias:
            continue
        for column in columns_of(source_type.lower(), path.strip()):
            text = _column_text(column)
            if not text:
                continue
            if qualified and name:
                text = f"{name}.{text}"
            items.append(Completion(text, text, "column"))
    return items


def columns_of(source_type: str, path: str) -> list:
    """Column names of one datasource, or [] when they cannot be read."""
    if source_type in ("gee", "google_earth_engine"):
        fields = path.split("|")
        datasets = fields[1].strip("[] ") if len(fields) > 1 else ""
        bands = []
        for dataset in datasets.split(","):
            for marker, key in _GEE_BANDS.items():
                if marker in dataset:
                    bands += MetadataProvider.DATASET_ATTRIBUTES[key]
                    break
        return bands + GEE_COLUMNS
    file_path = path.split("|")[0].strip()
    try:
        stamp = os.path.getmtime(file_path)
    except OSError:
        return []
    return list(_file_columns(source_type, path, stamp))


@functools.lru_cache(maxsize=64)
def _file_columns(source_type, path, stamp):
    parts = [part.strip() for part in path.split("|")]
    try:
        if source_type == "csv":
            frame = pd.read_csv(parts[0], nrows=0)
        elif source_type == "excel":
            frame = pd.read_excel(parts[0], nrows=0)
        elif source_type == "sqlite" and len(parts) > 1:
            connection = sqlite3.connect(f"file:{parts[0]}?mode=ro", uri=True)
            try:
                rows = connection.execute("select name from pragma_table_info(?)", (parts[1],))
                return tuple(row[0] for row in rows)
            finally:
                connection.close()
        elif source_type in ("json", "xml", "html"):
            if os.path.getsize(parts[0]) > 5_000_000:  # would stall the typing
                return ()
            if source_type == "json":
                with open(parts[0], encoding="utf-8-sig") as handle:
                    data = json.load(handle)
                frame = pd.DataFrame(data)
            elif source_type == "xml":
                frame = pd.read_xml(parts[0])
            else:
                frame = pd.read_html(parts[0])[0]
        else:
            return ()
    except Exception:  # half-typed path, unreadable or odd file: no columns
        logger.debug("Could not read the columns of %s", path, exc_info=True)
        return ()
    return tuple(str(column) for column in frame.columns)
