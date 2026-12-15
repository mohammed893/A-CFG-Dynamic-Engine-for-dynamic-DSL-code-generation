"""
What the "Insert into Query" and "Insert Area" buttons do to the query text.

Pure string functions (no GUI imports): each takes the query and the cursor
position and returns the new query and where the cursor should go.

The buttons used to paste a bare fragment at the cursor - a dataset id, or
"0|0|0|AREA(...)" - which only made a valid query if the cursor happened to
be in exactly the right spot inside a {gee:...} source. They now edit the
source itself.
"""

import math
import re
from dataclasses import dataclass

from app.core.gee_path import GEE_TYPES, Circle, Polygon, area_reference, split_shape

# Words an area cannot be called, because the lexer reads them as something else.
_TAKEN_NAMES = set(
    "select from into where like insert and order group or not distinct by asc "
    "desc limit tail values update set delete as join inner left right full "
    "outer on sum mean median min max count nunique std var first last prod sem "
    "size quantile area circle".split()
)

_METRES_PER_DEGREE = 111_320

# Comments are matched first so that braces inside them are ignored.
_COMMENT_OR_SOURCE = re.compile(r"(/\*.*?\*/)|\{([^{}]+)\}", re.DOTALL)


@dataclass(frozen=True)
class Source:
    """One {gee:...} literal: text[start:end] is what is between the braces."""

    start: int
    end: int

    def contains(self, cursor: int) -> bool:
        return self.start - 1 < cursor <= self.end


def find_gee_sources(query: str) -> list:
    sources = []
    for match in _COMMENT_OR_SOURCE.finditer(query):
        content = match.group(2)
        if content and content.split(":", 1)[0].strip().lower() in GEE_TYPES and ":" in content:
            sources.append(Source(match.start(2), match.end(2)))
    return sources


def _source_at(sources, cursor):
    return next((source for source in sources if source.contains(cursor)), None)


def area_identifier(display_name: str, number: int = 1) -> str:
    """Turn an area's name from a CSV into a name the language accepts."""
    name = re.sub(r"[^A-Za-z0-9_]+", "_", display_name).strip("_")
    if not name:  # e.g. a name written entirely in Arabic
        return f"area_{number}"
    if name[0].isdigit():
        return f"area_{name}"
    if name.lower() in _TAKEN_NAMES:
        return f"{name}_area"
    return name


def square_around(lon: float, lat: float, half_side_metres: float) -> Polygon:
    d_lat = half_side_metres / _METRES_PER_DEGREE
    d_lon = half_side_metres / (_METRES_PER_DEGREE * max(math.cos(math.radians(lat)), 0.01))
    return Polygon(
        tuple(
            (round(lon + x * d_lon, 6), round(lat + y * d_lat, 6))
            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        )
    )


def _definition(name: str, shape) -> str:
    text = shape.text()
    if isinstance(shape, Polygon):
        text = text[len("AREA") :]  # AREA name = ((..),(..),(..));
    return f"AREA {name} = {text};"


def _blank_comments(query: str) -> str:
    return re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), query, flags=re.DOTALL)


def _define_area(query: str, name: str, shape):
    """Add "AREA name = ...;", replacing an existing definition of that name.
    Returns (new query, length change before the statement's sources)."""
    definition = _definition(name, shape)
    visible = _blank_comments(query)
    existing = re.search(rf"\b(?i:area)\s+{name}\s*=\s*[^;]*;", visible)
    if existing:
        start, end = existing.span()
        return query[:start] + definition + query[end:], len(definition) - (end - start)

    previous = list(re.finditer(r"\b(?i:area)\s+\w+\s*=\s*[^;{}]*;", visible))
    if previous:
        position = previous[-1].end()
        added = "\n" + definition
    else:
        # before the first word of the query, after any leading comment
        first = re.search(r"\S", visible)
        position = first.start() if first else len(query)
        added = definition + "\n"
    return query[:position] + added + query[position:], len(added)


def _use_area(content: str, name: str):
    """The content of a gee literal, switched to AREA(name); None if it does
    not yet have the project|dataset|start|end fields."""
    source_type, path = content.split(":", 1)
    before, keyword, _ = split_shape(path)
    fields = before.split("|")
    if len(fields) < 4 or not all(field.strip() for field in fields[:4]):
        return None
    kept = fields[:4]
    # An area query keeps the resolution it asked for. A point query's scale
    # is not carried over: metres-per-pixel that suit a point can be far too
    # fine for a whole area.
    if keyword and len(fields) >= 7 and re.fullmatch(r"\s*\d*\.?\d+\s*", fields[6]):
        if float(fields[6]) > 0:
            kept += ["_", "_", fields[6].strip()]
    return f"{source_type}:{'|'.join(kept)}|AREA({name})"


def set_area(query: str, cursor: int, name: str, shape):
    """Define area `name` and point the query's Earth Engine source(s) at it.

    With the cursor inside a source, only that one changes; otherwise all do
    (so both sides of a join cover the same ground). Returns
    (new query, new cursor, number of sources changed).
    """
    sources = find_gee_sources(query)
    inside = _source_at(sources, cursor)
    targets = [inside] if inside else sources

    changed = 0
    new_query = query
    for source in reversed(targets):  # from the end, so offsets stay valid
        replacement = _use_area(query[source.start : source.end], name)
        if replacement is not None:
            new_query = new_query[: source.start] + replacement + new_query[source.end :]
            changed += 1

    # A source still being typed ("{gee:p|ds|start|end|") : put the reference
    # at the cursor instead.
    if not changed:
        opened = re.search(r"\{\s*(?:gee|google_earth_engine)\s*:[^{}]*$", new_query[:cursor], re.I)
        if opened:
            reference = f"AREA({name})"
            if not new_query[:cursor].rstrip().endswith("|"):
                reference = "|" + reference
            new_query = new_query[:cursor] + reference + new_query[cursor:]
            cursor += len(reference)
            changed = 1

    if not new_query.strip():
        new_query = template_query("ECMWF/ERA5_LAND/DAILY_AGGR", "2024-01-01", "2024-01-31", name)
        changed = 1
    new_query, _ = _define_area(new_query, name, shape)
    marker = f"AREA({name})"
    position = new_query.find(marker)
    return new_query, position + len(marker) if position >= 0 else len(new_query), changed


def template_query(dataset: str, start: str, end: str, area_name: str) -> str:
    return (
        "SELECT *\n"
        f"FROM {{gee:YOUR_PROJECT|{dataset}|{start}|{end}|AREA({area_name})}};"
    )


class AmbiguousSource(ValueError):
    """Several Earth Engine sources, and the cursor is in none of them."""


def set_dataset(query: str, cursor: int, dataset: str):
    """Put `dataset` into the Earth Engine source at the cursor (or the only
    one). Inside a [list] it is added to the list. Returns (new query, new
    cursor), or None when the query has no Earth Engine source to edit."""
    sources = find_gee_sources(query)
    if not sources:
        return None
    source = _source_at(sources, cursor)
    if source is None:
        if len(sources) > 1:
            raise AmbiguousSource(
                "The query has several {gee:...} sources. Click inside the one "
                "you want to change, then press the button again."
            )
        source = sources[0]

    source_type, path = query[source.start : source.end].split(":", 1)
    fields = path.split("|")
    if len(fields) < 2:
        return None
    current = fields[1].strip()
    if current.startswith("[") and current.endswith("]"):
        listed = [d.strip() for d in current[1:-1].split(",") if d.strip()]
        if dataset not in listed:
            listed.append(dataset)
        fields[1] = f"[{','.join(listed)}]"
    else:
        fields[1] = dataset
    content = f"{source_type}:{'|'.join(fields)}"
    new_query = query[: source.start] + content + query[source.end :]
    new_cursor = source.start + len(source_type) + 1 + len("|".join(fields[:2]))
    return new_query, new_cursor


def with_template(query: str, cursor: int, dataset: str, start: str, end: str):
    """For an empty editor: a runnable starting query for `dataset`, over a
    circle the user can then move."""
    circle = Circle(31.2357, 30.0444, 5000)
    new_query = (
        _definition("my_area", circle) + "\n" + template_query(dataset, start, end, "my_area")
    )
    return new_query, new_query.index("YOUR_PROJECT") + len("YOUR_PROJECT")
