"""
The path part of a {gee:...} datasource, and the areas it can name.

    project|dataset|start|end|lon|lat|scale              a single point
    project|dataset|start|end|AREA((lon,lat),...)        a polygon
    project|dataset|start|end|CIRCLE((lon,lat),radius)   a circle, radius in metres
    project|dataset|start|end|AREA(name)                 an area defined with
                                                         "AREA name = ...;"

The area forms may also keep the lon|lat|scale fields before the area (the
older "_|_|_|AREA(...)" spelling); a number in the scale field is then used
as the sampling resolution.

This is the single reader of that syntax, shared by the compiler, the GEE
extractor and the GUI. It has no dependencies, so any of them can import it.
"""

import re
from dataclasses import dataclass
from typing import Optional, Tuple

GEE_TYPES = ("gee", "google_earth_engine")

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_POINT = rf"\(\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\)"
_SHAPE_CLAUSE = re.compile(r"\|\s*(AREA|CIRCLE)\s*\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)
_POINT_LIST = re.compile(rf"\s*{_POINT}(?:\s*,\s*{_POINT})*\s*")
_CIRCLE_BODY = re.compile(rf"\s*{_POINT}\s*,\s*({_NUMBER})\s*")
_AREA_NAME = re.compile(r"\s*([A-Za-z_][A-Za-z_0-9]*)\s*")


def _number_text(value: float) -> str:
    return f"{value:.7f}".rstrip("0").rstrip(".")


def _check_point(lon: float, lat: float) -> None:
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError(
            f"Point ({_number_text(lon)}, {_number_text(lat)}) is out of range; "
            "points are written as (longitude, latitude)."
        )


@dataclass(frozen=True)
class Polygon:
    points: Tuple[Tuple[float, float], ...]

    def __post_init__(self):
        for lon, lat in self.points:
            _check_point(lon, lat)
        if len(set(self.points)) < 3:
            raise ValueError("A polygon area needs at least 3 different points.")

    def text(self) -> str:
        points = ",".join(
            f"({_number_text(lon)},{_number_text(lat)})" for lon, lat in self.points
        )
        return f"AREA({points})"

    def center(self) -> Tuple[float, float]:
        corners = list(self.points)
        if len(corners) > 1 and corners[0] == corners[-1]:
            corners.pop()  # a closed ring repeats its first point
        return (
            sum(lon for lon, _ in corners) / len(corners),
            sum(lat for _, lat in corners) / len(corners),
        )


@dataclass(frozen=True)
class Circle:
    lon: float
    lat: float
    radius: float  # metres

    def __post_init__(self):
        _check_point(self.lon, self.lat)
        if not self.radius > 0:
            raise ValueError("A circle's radius must be a positive number of metres.")

    def text(self) -> str:
        return (
            f"CIRCLE(({_number_text(self.lon)},{_number_text(self.lat)}),"
            f"{_number_text(self.radius)})"
        )

    def center(self) -> Tuple[float, float]:
        return self.lon, self.lat


@dataclass(frozen=True)
class GEESource:
    project: str
    datasets: Tuple[str, ...]
    start: str
    end: str
    lon: Optional[str] = None
    lat: Optional[str] = None
    scale: Optional[float] = None  # None when absent or a placeholder
    shape: object = None  # Polygon, Circle, or None for a point


def split_shape(path: str):
    """Split a path into (everything before the area clause, the clause's
    keyword, the text inside its parentheses); (path, None, None) if the
    path has no area clause."""
    match = _SHAPE_CLAUSE.search(path)
    if not match:
        return path, None, None
    return path[: match.start()], match.group(1).upper(), match.group(2)


def area_reference(path: str) -> Optional[str]:
    """The name in "...|AREA(name)", or None."""
    _, keyword, body = split_shape(path)
    if keyword == "AREA" and body is not None:
        name = _AREA_NAME.fullmatch(body)
        if name:
            return name.group(1)
    return None


def parse_shape(keyword: str, body: str):
    if keyword == "AREA":
        if _POINT_LIST.fullmatch(body):
            return Polygon(
                tuple((float(lon), float(lat)) for lon, lat in re.findall(_POINT, body))
            )
        raise ValueError(
            "AREA(...) takes a list of points, AREA((lon,lat),(lon,lat),(lon,lat)), "
            "or the name of a defined area, AREA(name)."
        )
    circle = _CIRCLE_BODY.fullmatch(body)
    if circle:
        return Circle(*(float(value) for value in circle.groups()))
    raise ValueError("A circle is written CIRCLE((lon,lat), radius_in_metres).")


def _fields(path: str):
    path = path.strip()
    if path.startswith("{") and path.endswith("}"):
        path = path[1:-1]
    return [field.strip() for field in path.split("|")]


def _scale(text: str) -> Optional[float]:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_gee_path(path: str) -> GEESource:
    """Read a gee path. Raises ValueError with a readable message."""
    path = path.strip()
    if path.startswith("{") and path.endswith("}"):
        path = path[1:-1]
    before, keyword, body = split_shape(path)
    fields = _fields(before)

    if keyword is None:
        if re.match(r"\s*(AREA|CIRCLE)\b", fields[-1], re.IGNORECASE):
            raise ValueError(f"Could not read the area '{fields[-1]}'; check its brackets.")
        if len(fields) < 7:
            raise ValueError(
                f"Expected at least 7 parts "
                f"(project|dataset|start|end|lon|lat|scale), "
                f"got {len(fields)}: {fields}"
            )
        shape = None
    else:
        if len(fields) != 4 and len(fields) < 7:
            raise ValueError(
                "An area query is written project|dataset|start|end|AREA(...)."
            )
        shape = parse_shape(keyword, body)

    block = fields[1]
    if block.startswith("[") and block.endswith("]"):
        datasets = tuple(d.strip() for d in block[1:-1].split(",") if d.strip())
    else:
        datasets = (block,)

    point = fields[4:7] if len(fields) >= 7 else (None, None, None)
    return GEESource(
        project=fields[0],
        datasets=datasets,
        start=fields[2],
        end=fields[3],
        lon=point[0],
        lat=point[1],
        scale=_scale(point[2]) if point[2] is not None else None,
        shape=shape,
    )


def resolve_areas(path: str, areas: dict) -> str:
    """Used by the compiler: replace AREA(name) by the shape defined under
    that name, and check and normalise an inline area. A path without an
    area clause is returned as it is (apart from whitespace around fields,
    which would otherwise put line breaks into the generated code).

    areas maps a name to a Polygon or a Circle.
    """
    path = re.sub(r"\s*[\r\n]\s*", "", path)
    before, keyword, body = split_shape(path)
    if keyword is None:
        return "|".join(_fields(path))
    name = area_reference(path)
    if name is not None:
        if name not in areas:
            defined = ", ".join(areas) or "none"
            raise ValueError(
                f"Area '{name}' is not defined (defined areas: {defined}). "
                f"Define it before SELECT: AREA {name} = ((lon,lat),(lon,lat),(lon,lat));"
            )
        shape = areas[name]
    else:
        shape = parse_shape(keyword, body)
    resolved = "|".join(_fields(before) + [shape.text()])
    parse_gee_path(resolved)  # report a wrong number of fields now
    return resolved
