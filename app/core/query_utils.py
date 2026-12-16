"""
Small, dependency-free utilities genuinely shared between the compiler
(app.compiler.yacc, at compile time) and the ETL runtime (app.etl.helpers/
app.etl.core, at execution time).

Code-quality scan, item 6/12: these two functions used to live in
app/etl/helpers.py, which app.compiler.yacc imported from directly
(`from app.etl.helpers import is_coordinate_like_column,
_arith_expr_display_name`). That created a real package-level cycle:
app/etl/helpers.py itself does `from app.compiler.ast_nodes import *`,
so importing app.compiler.yacc could require app.etl.helpers to already
be fully initialized, while importing app.etl.helpers could require
app.compiler's package __init__ (which eagerly imports yacc.py) to
already be fully initialized. In practice this only "worked" because
app/__init__.py happens to import app.compiler before app.etl, papering
over the cycle with an implicit, undocumented ordering dependency that
would break the moment that import order ever changed.

Both functions here are pure string/dict logic with no dependency on
app.compiler.ast_nodes or anything else in either package, so they
belong in app.core instead - the same already-established, dependency-
free home both app.compiler and app.etl already import from for errors/
result_monad - rather than in either side of the actual cycle.
app.compiler.yacc now imports them from here directly; app.etl.helpers
re-exports them from here too, so every existing caller of
app.etl.helpers.is_coordinate_like_column /
app.etl.helpers._arith_expr_display_name keeps working unchanged.
"""

# Tokens (as whole, underscore/hyphen-delimited words) that mark a join
# column as a geographic coordinate, for deciding whether to auto-apply the
# small +/-0.0001 degree tolerance intended for GPS-precision mismatches
# between data sources.
#
# Shared by the compiler (app.compiler.yacc, which decides this at compile
# time for a query's primary JOIN column) and the runtime multi-column/
# OR-join helpers in app.etl.helpers (join_multi / join_with_or, which need
# the same decision for columns that are only known once a query actually
# runs).
#
# This used to be a bare substring check - `"x" in column_name.lower()` -
# which fires on any column whose name merely *contains* the letter "x" or
# "y" anywhere, not just real coordinate columns: ordinary numeric columns
# like "salary", "tax_rate", "year", "index", or "max_score" all contain
# "x" or "y" as a substring. That silently turned an exact-equality JOIN
# on any such column into an approximate one - confirmed directly: joining
# two tables `ON A.salary == B.salary` matched a row where the salaries
# were 50000.00001 and 50000.00000 (not equal) as if they were, purely
# because "salary" contains a "y".
#
# Splitting the column name into whole underscore/hyphen-delimited tokens
# and checking for an exact token match avoids this: "coord_x" and "pos_y"
# still match (their "x"/"y" token is a standalone word), while "salary",
# "tax_rate", "year", "index", and "max_score" no longer do (none of them
# contain "x" or "y" as a standalone token).
_COORDINATE_TOKENS = {"lat", "latitude", "lon", "longitude", "x", "y"}


def is_coordinate_like_column(column_name: str) -> bool:
    tokens = column_name.lower().replace("-", "_").split("_")
    return any(token in _COORDINATE_TOKENS for token in tokens)


_ARITH_OP_WORDS = {
    "+": "plus",
    "-": "minus",
    "*": "times",
    "/": "div",
    "%": "mod",
}


_ARITH_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "%": 2}


def _needs_group(child, parent_op: str, is_right: bool) -> bool:
    if not isinstance(child, dict):
        return False
    below = _ARITH_PRECEDENCE[child["type"]] - _ARITH_PRECEDENCE[parent_op]
    return below < 0 or (below == 0 and is_right)


def parse_datasource(raw: str) -> tuple:
    """Split a {type:path} datasource literal's content - already stripped
    of its surrounding braces by the lexer's t_DATASOURCE, but nothing
    else - into its (type, path) parts, on the first colon only (so a
    Windows path or a URL after the first colon is left alone).

    Strips incidental whitespace around both parts, so a query written
    with readability spaces inside the braces - "{ csv: path }" or
    "{csv : path }" - resolves to the same (type, path) as the tightly
    written "{csv:path}". Without this, t_DATASOURCE's own stripping of
    just the outer braces (not whatever is inside them) is passed straight
    through: " csv" is not a key any datasource registry recognizes, so
    the query fails with a "not supported datasource type" error that
    gives no hint the type name itself has a stray leading space.

    Used by app.compiler.yacc at compile time for every SELECT/JOIN/
    INSERT/UPDATE/DELETE datasource.
    """
    file_type, file_path = raw.split(":", 1)
    return file_type.strip(), file_path.strip()


def _arith_expr_display_name(expr) -> str:
    """Deterministic, readable auto-name for an unaliased computed column
    (SELECT's "columns : arith_expr" and GROUP BY/ORDER BY's own computed
    expressions), mirroring how aggregation_function's own result columns
    are already auto-named (f"{func}_{column}"). "price * 2" ->
    "price_times_2"; "price * quantity + 1" -> "price_times_quantity_plus_1".

    Needed both at compile time (app.compiler.yacc, for SELECT's parse-time
    auto-naming) and at runtime (app.etl.core.transform_select, which
    materializes GROUP BY/ORDER BY's computed expressions from only the
    bare expr dict, with no compiler context) - one shared implementation
    avoids the two ever silently drifting apart.
    """
    if isinstance(expr, dict):
        op = expr["type"]
        left = _arith_expr_display_name(expr["left"])
        right = _arith_expr_display_name(expr["right"])
        # Parentheses are not kept in the tree, so a group that binds
        # differently from plain left-to-right precedence is marked in the
        # name: "(a + b) * c" must not be called the same as "a + b * c".
        if _needs_group(expr["left"], op, is_right=False):
            left = f"open_{left}_close"
        if _needs_group(expr["right"], op, is_right=True):
            right = f"open_{right}_close"
        return f"{left}_{_ARITH_OP_WORDS[op]}_{right}"
    if isinstance(expr, str):
        # A bare column name, a "[N]" positional index, or a quoted string
        # literal - stringify whatever it is into something name-safe.
        return expr.strip('"').strip("[]").replace(".", "_")
    if isinstance(expr, float) and expr.is_integer():
        return str(int(expr))
    return str(expr).replace(".", "_").replace("-", "neg")
