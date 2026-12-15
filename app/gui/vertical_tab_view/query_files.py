"""
Reading, writing and naming saved query files.

Kept free of any GUI import so it can be tested on its own.
"""

import os
import re

SAVE_DIRECTORY = "saved_queries"
EXTENSION = ".sql"
FILE_TYPES = [("Query files", "*.sql *.txt"), ("All files", "*.*")]
QUERY_EXTENSIONS = (".sql", ".txt")
MAX_AUTOLOAD_BYTES = 1_000_000  # anything bigger is not a hand-written query

_GEE_SOURCE = re.compile(
    r"\{\s*(?:gee|google_earth_engine)\s*:\s*[^|{}]+\|([^|{}]+)\|([^|{}]+)\|([^|{}]+)\|",
    re.IGNORECASE,
)


def read_text_file(file_path) -> str:
    """Read a text file whatever its encoding (Excel UTF-8 with BOM, Arabic Windows, etc.)."""
    with open(file_path, "rb") as f:
        raw = f.read()
    for encoding in ("utf-8-sig", "cp1256", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def read_query_file(file_path) -> str:
    return read_text_file(file_path).replace("\r\n", "\n").replace("\r", "\n")


def write_query_file(file_path, text: str) -> None:
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(text)


def save_directory() -> str:
    """The folder the Open and Save dialogs start in (created on first use)."""
    path = os.path.join(os.getcwd(), SAVE_DIRECTORY)
    os.makedirs(path, exist_ok=True)
    return path


def _natural_order(name: str):
    """Sort "query 2" before "query 10"."""
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]


def saved_query_files() -> list:
    """The queries in the save folder, in name order."""
    folder = os.path.join(os.getcwd(), SAVE_DIRECTORY)
    if not os.path.isdir(folder):  # nothing saved yet; do not create it here
        return []
    found = []
    for name in sorted(os.listdir(folder), key=_natural_order):
        path = os.path.join(folder, name)
        if (
            not name.startswith(".")
            and name.lower().endswith(QUERY_EXTENSIONS)
            and os.path.isfile(path)
            and os.path.getsize(path) <= MAX_AUTOLOAD_BYTES
        ):
            found.append(path)
    return found


def _safe_name(text: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\[\]\s]+', "_", text)
    return text.strip("._")[:100]


def default_filename(query: str, title: str) -> str:
    """The name suggested in the Save dialog: the tab's title if the user
    renamed it, otherwise a description of an Earth Engine query, otherwise
    the tab's numbered title."""
    gee = _GEE_SOURCE.search(query)
    if gee and re.fullmatch(r"Query \d+", title.strip()):
        dataset, start, end = (part.strip() for part in gee.groups())
        title = f"GEE_{dataset}_{start}_to_{end}"
    return (_safe_name(title) or "query") + EXTENSION
