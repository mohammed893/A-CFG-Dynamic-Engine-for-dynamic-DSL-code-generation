"""
What the map view needs to know about the Earth Engine sources of a query.

It is read from the generated Python that was actually executed, where area
names are already replaced by their shapes and any edits made in the Python
box are included - not from the query text, which may have changed since.
"""

import ast
import logging

from app.core.gee_path import GEE_TYPES, Circle, Polygon, parse_gee_path

logger = logging.getLogger(__name__)


def _metadata(path: str) -> dict:
    source = parse_gee_path(path)
    info = {
        "project": source.project,
        "dataset": ", ".join(source.datasets),
        "start_date": source.start,
        "end_date": source.end,
        "scale": source.scale,
        "is_area": source.shape is not None,
        "coordinates": [],
        "radius": None,
    }
    if isinstance(source.shape, Polygon):
        info["coordinates"] = [list(point) for point in source.shape.points]
    elif isinstance(source.shape, Circle):
        info["radius"] = source.shape.radius
    if source.shape is None:
        info["longitude"], info["latitude"] = float(source.lon), float(source.lat)
    else:
        info["longitude"], info["latitude"] = source.shape.center()
    return info


def extract_gee_metadata(python_code: str):
    """One dict per etl.extract('gee', ...) call, or None if there is none."""
    try:
        tree = ast.parse(python_code or "")
    except SyntaxError:
        return None
    found = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "extract"
            and len(node.args) >= 2
            and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in node.args[:2])
            and node.args[0].value.lower() in GEE_TYPES
        ):
            continue
        try:
            found.append(_metadata(node.args[1].value))
        except ValueError:
            logger.warning("Could not read GEE source %r", node.args[1].value)
    return found or None
