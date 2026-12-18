from app.compiler.ast_nodes import (
    AggregationNode,
    ColumnIndexNode,
    ColumnNameNode,
    ExpressionNode,
    OrderByNode,
    OrderByParameter,
    SortingWay,
)
from app.compiler.ml_codegen import MLCodegenError, build_ml_code
from app.core.errors import ParserError
from app.etl.helpers import is_coordinate_like_column, _arith_expr_display_name
from app.core.query_utils import parse_datasource
from app.core.gee_path import GEE_TYPES, Circle, Polygon, resolve_areas


start = "start"

# Operator precedence for boolean conditions, lowest to highest.
#
# Without this table, the grammar below has no way to resolve the
# shift/reduce conflicts that come from "conditions AND conditions",
# "conditions OR conditions" and "NOT conditions" all being able to
# extend an already-reduced `conditions` - PLY resolves every such
# conflict by always shifting (the LALR default), which groups a
# multi-operator condition by raw left-to-right parse order instead of
# by the "NOT, then AND, then OR" precedence every SQL-like language
# uses. That silently changes which rows a query matches: confirmed
# directly, `WHERE a == 1 AND b == 1 OR c == 1` was being parsed as
# `a AND (b OR c)` instead of the conventional `(a AND b) OR c`, and
# `WHERE NOT a == 1 AND b == 1` as `NOT (a AND b)` instead of
# `(NOT a) AND b` - both change which rows come back on real data.
#
# Declaring precedence (OR lowest, AND next, NOT highest, matching
# standard precedence) lets PLY resolve these conflicts the way a user
# would expect instead of by shift-by-default, without touching the
# grammar's shape or any other conflict (the COMMA/JOIN shift/reduce
# conflicts elsewhere are unrelated to boolean operators and are left
# exactly as they were - they already resolve correctly by shifting).
precedence = (
    ("left", "OR"),
    ("left", "AND"),
    ("right", "NOT"),
)


# Coordinate-column detection (used to auto-apply JOIN tolerance) lives in
# app.core.query_utils as is_coordinate_like_column (code-quality scan, item
# 6/12 moved it there from app.etl.helpers to break a circular import -
# see that module's docstring), shared with the runtime join_multi/
# join_with_or helpers in app.etl.helpers/app.etl.core, which need the exact
# same decision for columns only known once a query actually runs. Kept
# under its old private name here too, since every call site in this file
# already uses it and a rename buys nothing.
_is_coordinate_like_column = is_coordinate_like_column


def _strip_string_quotes(value):
    # The STRING token keeps its surrounding double quotes (p_select's
    # WHERE/filter codegen relies on that to embed them as valid Python
    # literals). For a literal that becomes an actual cell/column value
    # rather than staying embedded in a condition tree - INSERT's VALUES
    # and UPDATE's SET assignments - those quote characters must not be
    # part of the value itself, so they're stripped here instead of
    # changing the shared token. Shared by p_insert and p_update rather
    # than each keeping its own copy of the same local closure.
    if isinstance(value, str) and len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _to_dnf_clauses(cond):
    """
    Convert a possibly-nested ON-condition tree (simple {left, right}
    equality leaves combined with AND/OR) into full disjunctive normal
    form: a list of AND-clauses, each clause itself a list of the simple
    {left, right} leaf conditions it combines with AND. The overall
    condition is the OR, across clauses, of each clause's AND.

    Handles arbitrary nesting, not just a single top-level OR - e.g.
    "(A OR B) AND (C OR D)" distributes into 4 clauses: [A,C], [A,D],
    [B,C], [B,D] - via the standard OR-distributes-over-AND identity,
    applied bottom-up and recursively so it isn't limited to one level.
    """
    if isinstance(cond, dict) and "operator" in cond:
        operator = cond["operator"].upper()
        left_clauses = _to_dnf_clauses(cond["left"])
        right_clauses = _to_dnf_clauses(cond["right"])
        if operator == "OR":
            return left_clauses + right_clauses
        # AND: distribute - every left-clause combined with every
        # right-clause, so a clause from either side that itself came
        # from a nested OR is paired with each alternative on the other
        # side rather than just the first.
        return [lc + rc for lc in left_clauses for rc in right_clauses]
    # Simple leaf condition: {'left': ..., 'right': ...}.
    return [[cond]]


def p_start(p):
    """start : area_definitions select
    | insert
    | update
    | delete
    | ml_statement"""
    p[0] = p[len(p) - 1]


###########################
# ==== AREA DEFINITIONS ===
###########################

# "AREA farm = ((lon,lat),(lon,lat),(lon,lat));" or
# "AREA field = CIRCLE((lon,lat), radius_in_metres);" before a SELECT, used
# as AREA(farm) inside a {gee:...} datasource. AREA and CIRCLE are not
# reserved words (a column may well be called "area"), so they are matched
# as identifiers and checked here.


def _syntax_error(message, p, n=1):
    return ParserError(message, p[n], p.lineno(n), p.lexpos(n))


def p_area_definitions_empty(p):
    "area_definitions : empty"
    # Reduced once at the start of every SELECT, so no definition can leak
    # from one query into the next.
    p.parser.areas = {}


def p_area_definitions(p):
    "area_definitions : area_definitions area_definition"


def p_area_definition(p):
    "area_definition : SIMPLE_COLNAME SIMPLE_COLNAME EQUAL area_shape SIMICOLON"
    if p[1].lower() != "area":
        raise _syntax_error(
            f"Syntax error at '{p[1]}': expected SELECT, or AREA name = ...;", p
        )
    name = p[2]
    if name in p.parser.areas:
        raise _syntax_error(f"Area '{name}' is defined twice.", p, 2)
    p.parser.areas[name] = p[4]


def p_area_shape_polygon(p):
    "area_shape : LPAREN area_points RPAREN"
    try:
        p[0] = Polygon(tuple(p[2]))
    except ValueError as error:
        raise _syntax_error(str(error), p)


def p_area_shape_circle(p):
    "area_shape : SIMPLE_COLNAME LPAREN area_point COMMA NUMBER RPAREN"
    if p[1].lower() != "circle":
        raise _syntax_error(
            f"Syntax error at '{p[1]}': an area is a list of points or "
            "CIRCLE((lon,lat), radius).",
            p,
        )
    try:
        p[0] = Circle(p[3][0], p[3][1], float(p[5]))
    except ValueError as error:
        raise _syntax_error(str(error), p)


def p_area_points(p):
    """area_points : area_point
    | area_points COMMA area_point"""
    p[0] = [p[1]] if len(p) == 2 else p[1] + [p[3]]


def p_area_point(p):
    "area_point : LPAREN NUMBER COMMA NUMBER RPAREN"
    p[0] = (float(p[2]), float(p[4]))


def _resolve_datasource(p, datasource):
    """parse_datasource(), plus area names replaced in a gee path."""
    file_type, file_path = parse_datasource(datasource)
    if file_type.lower() in GEE_TYPES:
        try:
            file_path = resolve_areas(file_path, p.parser.areas)
        except ValueError as error:
            raise ParserError(str(error), datasource, p.lineno(1), p.lexpos(1))
    return file_type, file_path


def p_empty(p):
    "empty :"
    pass


def p_error(p):
    if p is None:  # the query ran out before the statement was complete
        raise ParserError(
            "Syntax error: the query ends too early. Is a ';' missing at the "
            "end, or the SELECT after the AREA definitions?",
            None,
            None,
            None,
        )
    value, line_number, position = p.value, p.lineno, p.lexpos
    raise ParserError(
        f"Syntax error at token '{value}' on line {line_number}, position {position}.",
        p.value,
        p.lineno,
        p.lexpos,
    )


# else:
#         raise ParserError("Syntax error at EOF")


###########################
# ==== SELECT STATEMENT​​ ====
###########################


def p_select(p):
    """select : SELECT distinct select_columns into_statement FROM table_source join_clauses where group order limit_or_tail SIMICOLON"""
    select_all_columns = p[3] == "__all__"
    # Note: p[3] is left exactly as the parser produced it here (either the
    # "__all__" sentinel string, or a list of column names/tuples). It is
    # rendered into the generated source further down via repr(), which
    # already produces correct, correctly-quoted Python syntax for both
    # cases — any pre-quoting here would double-quote the sentinel string.

    main_datasource = p[6]["datasource"]
    main_alias = p[6]["alias"]
    file_type, file_path = _resolve_datasource(p, main_datasource)

    load_stmt = ""
    if p[4]:
        load_type, load_path = parse_datasource(p[4])
        load_stmt = f"etl.load(transformed_data,'{load_type}','{load_path}')\n"

    # ---- Extract main data ----
    extract_code = f"extracted_data = etl.extract('{file_type}', '{file_path}')\n"

    # ---- Store alias mapping ----
    alias_mapping = {}
    if main_alias:
        alias_mapping[main_alias] = 'extracted_data'

    # Nested AND/OR conditions inside an ON clause are both handled via
    # _to_dnf_clauses (module level, near the top of this file), which
    # converts the whole tree into a list of AND-clauses or'd together -
    # a single clause for a plain AND-only (or single-condition) ON, more
    # than one when the ON clause genuinely uses OR anywhere in it. Both
    # the join codegen below and normalize_column's join-key check further
    # down use it, instead of the AND-only flattening this used to do,
    # so a join key used inside an OR is recognized too.

    # ---- JOIN CODE (multiple joins supported) ----
    join_clauses = p[7]  # List of join operations
    join_code = ""

    if join_clauses:
        for idx, join_clause in enumerate(join_clauses):
            join_type = join_clause['type']  # 'inner', 'left', 'right', 'full'
            join_ds = join_clause['datasource']
            join_alias = join_clause.get('alias')
            on_condition = join_clause['on']

            # Parse join datasource
            j_type, j_path = _resolve_datasource(p, join_ds)

            # Generate unique variable name for each join
            join_var = f"join_df_{idx}"

            # Extract join table
            join_code += f"{join_var} = etl.extract('{j_type}', '{j_path}')\n"

            # Store alias if exists
            if join_alias:
                alias_mapping[join_alias] = join_var

            # Perform join
            # Convert the ON clause (AND/OR of simple column-equality
            # conditions) into disjunctive normal form: a list of
            # AND-clauses, each a list of (left_col, right_col) pairs.
            # A plain ON clause (no OR anywhere) always produces exactly
            # one clause here - the common case below is unchanged for it.
            dnf_clauses_cols = []
            for clause in _to_dnf_clauses(on_condition):
                pairs = []
                for base_condition in clause:
                    left_col = base_condition['left'].split('.', 1)[-1]
                    right_col = base_condition['right'].split('.', 1)[-1]
                    pairs.append((left_col, right_col))
                dnf_clauses_cols.append(pairs)

            # Determine suffixes once per join: use alias or dataset index
            right_suffix = f"_{join_alias}" if join_alias else f"_t{idx+1}"

            if len(dnf_clauses_cols) == 1:
                # No genuine OR in this ON clause - keep the original,
                # unchanged codegen shape (a single etl.join() call for the
                # first pair, then an inline filter per additional ANDed
                # pair) rather than routing the common case through the
                # more general join_with_or helper.
                join_pairs = dnf_clauses_cols[0]
                for col_idx, (left_col, right_col) in enumerate(join_pairs):
                    if col_idx == 0:
                        # Auto-detect tolerance for coordinate/spatial columns
                        tolerance_val = "None"
                        if _is_coordinate_like_column(left_col):
                            # Use 0.0001 degree precision (~11 meters at equator)
                            tolerance_val = "0.0001"

                        # First join
                        join_code += f"extracted_data = etl.join(\n"
                        join_code += f"    extracted_data,\n"
                        join_code += f"    {join_var},\n"
                        join_code += f"    '{left_col}',\n"
                        join_code += f"    '{right_col}',\n"
                        join_code += f"    how='{join_type}',\n"
                        join_code += f"    left_suffix='',\n"
                        join_code += f"    right_suffix='{right_suffix}',\n"
                        join_code += f"    tolerance={tolerance_val}\n"
                        join_code += f")\n"
                    else:
                        # Additional joins on the same tables for remaining
                        # columns. pandas only appends `right_suffix` to a
                        # column that actually collides by name with
                        # something on the other side of the merge - a
                        # join-key column whose name is unique to this
                        # table is left unsuffixed. Assuming the suffixed
                        # form always applied here used to raise a
                        # KeyError whenever a second-or-later ANDed join
                        # column's name didn't happen to collide -
                        # confirmed directly: joining on a second column
                        # pair named differently on each side ("lkey" on
                        # the left, "rkey" on the right, so "rkey" never
                        # collides with anything) crashed with
                        # "KeyError: 'rkey_<suffix>'" instead of comparing
                        # the real (unsuffixed) column.
                        #
                        # Resolving which name is actually present at
                        # runtime fixes that - but only checking the
                        # *suffixed* name first, falling back to bare,
                        # works correctly: with left_suffix='' (the
                        # convention used everywhere here), a column whose
                        # name collides keeps a bare copy on the LEFT side
                        # regardless of what happens on the right, so "is
                        # the bare name present" is true either way and
                        # can't distinguish a real collision from none;
                        # "is the suffixed name present" can, since pandas
                        # only ever produces that name from an actual
                        # collision-driven rename - confirmed directly: a
                        # second join column genuinely sharing its name on
                        # both sides ("humidity" present verbatim in both
                        # tables) silently compared the left side's value
                        # to itself (always true, filtering nothing) when
                        # checked bare-first instead of comparing it to
                        # the right side's real value.
                        right_ref = (
                            f"(extracted_data['{right_col}{right_suffix}'] "
                            f"if '{right_col}{right_suffix}' in extracted_data.columns "
                            f"else extracted_data['{right_col}'])"
                        )

                        # Auto-detect tolerance for coordinate/spatial columns
                        if _is_coordinate_like_column(left_col):
                            # Use 0.0001 degree precision (~11 meters at equator)
                            join_code += f"# Additional join on {left_col} ≈ {right_col} (with tolerance 0.0001)\n"
                            join_code += f"extracted_data = extracted_data[\n"
                            join_code += f"    (abs(extracted_data['{left_col}'] - {right_ref}) <= 0.0001) |\n"
                            join_code += f"    (extracted_data['{left_col}'].isna() & {right_ref}.isna())\n"
                            join_code += f"]\n"
                        else:
                            # Exact match for non-coordinate columns
                            join_code += f"# Additional join on {left_col} = {right_col}\n"
                            join_code += f"extracted_data = extracted_data[\n"
                            join_code += f"    (extracted_data['{left_col}'] == {right_ref}) |\n"
                            join_code += f"    (extracted_data['{left_col}'].isna() & {right_ref}.isna())\n"
                            join_code += f"]\n"
            else:
                # Genuine OR somewhere in the ON clause: run each DNF
                # clause as its own join and union + dedupe the results,
                # with correct LEFT/RIGHT/FULL unmatched-row handling
                # (see app.etl.core.join_with_or).
                join_code += f"extracted_data = etl.join_with_or(\n"
                join_code += f"    extracted_data,\n"
                join_code += f"    {join_var},\n"
                join_code += f"    {dnf_clauses_cols!r},\n"
                join_code += f"    how='{join_type}',\n"
                join_code += f"    left_suffix='',\n"
                join_code += f"    right_suffix='{right_suffix}',\n"
                join_code += f")\n"

        # After all joins, drop duplicate coordinate columns (keep only the unsuffixed ones from main dataset)
        if join_clauses:
            suffixes_list = []
            for jdx, jc in enumerate(join_clauses):
                suffix = f"_{jc.get('alias')}" if jc.get('alias') else f"_t{jdx+1}"
                suffixes_list.append(suffix)
            
            # Same whole-token matching as _is_coordinate_like_column above,
            # inlined because this runs inside the *generated* query code at
            # execution time, not inside the compiler itself: a bare
            # substring check here (the previous `coord in col.lower()`)
            # would falsely match ordinary columns like "relation" or
            # "latency" (both contain "lat") and drop them after a join.
            join_code += f"# Drop duplicate coordinate columns from joined datasets\n"
            join_code += f"cols_to_drop = [col for col in extracted_data.columns if (set(col.lower().replace('-', '_').split('_')) & {{'latitude', 'longitude', 'lat', 'lon'}}) and any(col.endswith(s) for s in {suffixes_list})]\n"
            join_code += f"extracted_data = extracted_data.drop(columns=cols_to_drop, errors='ignore')\n"

    # ---- WHERE, GROUP, ORDER, LIMIT ----
    where_clause = p[8]
    group_clause = p[9]
    order_clause = p[10]
    limit_clause = p[11]

    # ==== Normalize SELECT, WHERE and GROUP column references based on alias -> real DataFrame columns ====

    # Build alias → suffix map (for pandas merge)
    alias_suffix = {}

    # main SELECT table gets no suffix (left_suffix='')
    if main_alias:
        alias_suffix[main_alias] = ""

    # join tables get unique suffixes based on alias or index
    if join_clauses:
        for idx, jc in enumerate(join_clauses):
            if jc['alias']:
                alias_suffix[jc['alias']] = f"_{jc['alias']}"
            else:
                alias_suffix[f"join_df_{idx}"] = f"_t{idx+1}"

    def normalize_column(col):
        """
        Resolve an "alias.name" reference to the column pandas will actually
        produce after the join. pandas only appends a suffix to columns that
        collide between the two sides of a merge, so the real name can only
        be known once the data is loaded — a plain-looking column (no
        collision) must NOT be forced to carry the suffix. Returns either the
        original string (no alias used) or a __RESOLVE_COL__(bare, suffixed)
        marker that the generated code resolves at runtime against the
        actual joined DataFrame's columns.

        col may also be an aggregation tuple, e.g. ("mean", "B.temperature")
        (SELECT mean(B.temperature) ...) - only the column reference inside
        it needs normalizing, not the aggregation function name. Known-issue
        fix (#8): col may instead be a computed-column marker, the 3-tuple
        ("__expr__", expr_tree, alias) - only the expression tree needs
        normalizing (via normalize_condition, which already walks any
        dict's "left"/"right" keys generically), not the "__expr__" marker
        itself or the column's own alias name.
        """
        if isinstance(col, tuple) and len(col) == 3 and col[0] == "__expr__":
            _marker, expr_tree, alias = col
            return (_marker, normalize_condition(expr_tree), alias)

        if isinstance(col, tuple):
            func, col_ref = col
            return (func, normalize_column(col_ref))

        if isinstance(col, str) and "." in col:
            alias, name = col.split(".", 1)

            # If this column is the actual pandas merge key for some join,
            # pandas always leaves it unsuffixed - that is only true of
            # the *first* pair of an ON clause's DNF form (what the join
            # codegen above actually passes as left_on/right_on to
            # etl.join/etl.join_multi for that clause); a second-or-later
            # ANDed pair is just an ordinary post-merge filter column and
            # is suffixed-or-not by genuine name collision like any other
            # column, so it must fall through to the normal
            # __RESOLVE_COL__ runtime check below rather than being
            # assumed unsuffixed too.
            for jc in (join_clauses or []):
                for clause in _to_dnf_clauses(jc['on']):
                    primary_condition = clause[0]
                    if primary_condition['left'].endswith("." + name) or \
                       primary_condition['right'].endswith("." + name):
                        return name  # genuine merge key → no suffix, known for certain

            suffix = alias_suffix.get(alias, "")
            if not suffix:
                return name
            # Unknown until runtime whether pandas suffixed this column.
            return f"__RESOLVE_COL__({name!r}, {f'{name}{suffix}'!r})"

        return col

    def normalize_condition(cond):
        """Recursively normalize alias.column references inside a WHERE/GROUP tree."""
        if isinstance(cond, dict):
            new_cond = dict(cond)
            for key in ("left", "right", "operand"):
                if key in new_cond:
                    new_cond[key] = normalize_condition(new_cond[key])
            return new_cond
        if isinstance(cond, list):
            return [normalize_condition(item) for item in cond]
        return normalize_column(cond)

    if not select_all_columns:
        p[3] = [normalize_column(c) for c in p[3]]

    def normalize_order_by(node):
        """
        Resolve alias.column references inside an ORDER BY clause the same
        way normalize_column does for SELECT/WHERE/GROUP. Unlike those,
        ORDER BY's AST is a tree of dataclasses (OrderByNode ->
        OrderByParameter -> ColumnNameNode/AggregationNode) rather than
        plain strings/dicts, so columns are normalized in place on the
        ColumnNameNode.name (and on AggregationNode.column.name) fields
        before the whole tree is repr()'d into the generated source below.
        """
        if node is None:
            return None
        for order_param in node.parameters:
            param = order_param.parameter
            if isinstance(param, ColumnNameNode) and "." in param.name:
                param.name = normalize_column(param.name)
            elif isinstance(param, AggregationNode) and isinstance(
                param.column, ColumnNameNode
            ) and "." in param.column.name:
                param.column.name = normalize_column(param.column.name)
            elif isinstance(param, ExpressionNode):
                # Known-issue fix (#8, ORDER BY clause): an ORDER BY
                # computed expression's alias.column references live
                # inside its own dict/str tree, same shape as a WHERE/
                # GROUP BY tree, so reuse normalize_condition on it too.
                param.expr = normalize_condition(param.expr)
        return node

    if join_clauses:
        # Only rewrite alias.column references when a join is actually present;
        # a plain (non-join) query keeps its columns exactly as written.
        where_clause = normalize_condition(where_clause)
        group_clause = normalize_condition(group_clause)
        order_clause = normalize_order_by(order_clause)

    # repr() of the COLUMNS/FILTER/GROUP structures above embeds
    # "__RESOLVE_COL__('bare', 'suffixed')" as a quoted *string* (since it's
    # nested inside a Python list/dict literal that was built from plain
    # strings). Turn those markers back into real resolve_col(...) calls in
    # the generated source so they execute against the live DataFrame.
    resolve_helper = ""
    columns_src = repr(p[3])
    where_src = repr(where_clause)
    group_src = repr(group_clause)
    order_src = repr(order_clause)
    if join_clauses:
        import re as _re

        def _unquote_resolver(text):
            # repr() may wrap the marker in single or double quotes depending
            # on whether the embedded column names themselves contain a
            # single quote; match either.
            return _re.sub(
                r"""(['"])__RESOLVE_COL__\((.*?)\)\1""",
                lambda m: f"resolve_col({m.group(2)})",
                text,
            )

        columns_src = _unquote_resolver(columns_src)
        where_src = _unquote_resolver(where_src)
        group_src = _unquote_resolver(group_src)
        order_src = _unquote_resolver(order_src)
        resolve_helper = (
            "def resolve_col(bare, suffixed, _df=extracted_data):\n"
            "    return bare if bare in _df.columns else suffixed\n"
        )

    # ---- Final generated code ----
    p[0] = (
        "from app import etl\n"
        "from app.compiler.ast_nodes import *\n\n"
        f"{extract_code}"
        f"{join_code}"
        f"{resolve_helper}"
        f"transformed_data = etl.transform_select(\n"
        f"   extracted_data,\n"
        f"   {{\n"
        f"        'COLUMNS':  {columns_src},\n"
        f"        'DISTINCT': {p[2]},\n"
        f"        'FILTER':   {where_src},\n"
        f"        'GROUP':    {group_src},\n"
        f"        'ORDER':    {order_src},\n"
        f"        'LIMIT_OR_TAIL': {limit_clause},\n"
        f"   }}\n"
        f")\n"
        f"{load_stmt}"
    )


###########################
# ==== TABLE SOURCE (with optional alias) ====
###########################
def p_table_source_with_explicit_alias(p):
    """table_source : DATASOURCE AS SIMPLE_COLNAME"""
    p[0] = {
        'datasource': p[1],
        'alias': p[3]
    }


def p_table_source_with_implicit_alias(p):
    """table_source : DATASOURCE SIMPLE_COLNAME"""
    p[0] = {
        'datasource': p[1],
        'alias': p[2]
    }


def p_table_source_no_alias(p):
    """table_source : DATASOURCE"""
    p[0] = {
        'datasource': p[1],
        'alias': None
    }


###########################
# ==== JOIN CLAUSES (support multiple joins) ====
###########################
def p_join_clauses(p):
    """join_clauses : join_clauses join_clause"""
    p[0] = p[1]
    p[0].append(p[2])


def p_join_clauses_single(p):
    """join_clauses : join_clause"""
    p[0] = [p[1]]


def p_join_clauses_empty(p):
    """join_clauses : empty"""
    p[0] = None


###########################
# ==== SINGLE JOIN CLAUSE ====
###########################
def p_join_clause(p):
    """join_clause : join_type table_source on_statement"""
    p[0] = {
        'type': p[1],
        'datasource': p[2]['datasource'],
        'alias': p[2].get('alias'),
        'on': p[3]
    }


###########################
# ==== JOIN TYPES ====
###########################
def p_join_type_implicit(p):
    """join_type : JOIN"""
    p[0] = 'inner'
    
def p_join_type_inner(p):
    """join_type : INNER JOIN"""
    p[0] = 'inner'

def p_join_type_left(p):
    """join_type : LEFT JOIN
                 | LEFT OUTER JOIN"""
    p[0] = 'left'


def p_join_type_right(p):
    """join_type : RIGHT JOIN
                 | RIGHT OUTER JOIN"""
    p[0] = 'right'


def p_join_type_full(p):
    """join_type : FULL JOIN
                 | FULL OUTER JOIN"""
    p[0] = 'outer'  # pandas uses 'outer' for FULL JOIN



###########################
# ==== ON STATEMENT (with complex conditions) ====
###########################
def p_on_statement(p):
    """on_statement : ON on_conditions"""
    p[0] = p[2]


def p_on_conditions_complex(p):
    """on_conditions : on_conditions AND on_conditions
                     | on_conditions OR on_conditions"""
    # For now, we'll support single condition
    # Complex conditions would need more sophisticated handling
    p[0] = {
        'operator': p[2],
        'left': p[1],
        'right': p[3]
    }


def p_on_conditions_base(p):
    """on_conditions : qualified_column EQUAL qualified_column"""
    p[0] = {
        'left': p[1],
        'right': p[3]
    }


###########################
# ==== QUALIFIED COLUMN (table.column or column) ====
###########################
# "column" already accepts the "table.column" form (see p_column_qualified
# above), so qualified_column is just an alias for it — kept as its own
# nonterminal so the ON-clause grammar reads clearly.
def p_qualified_column_no_table(p):
    """qualified_column : column"""
    p[0] = p[1]


###########################
# ==== DOT token (we need to add this) ====
###########################


def p_insert(p):
    "insert : INSERT INTO DATASOURCE icolumn VALUES insert_values SIMICOLON"

    # p[3] is the DATASOURCE token, already stripped of its {...} braces by
    # the lexer (t_DATASOURCE) - e.g. "csv:/path/to/file.csv". Split it into
    # (type, path) the same way p_select does, instead of passing the whole
    # string through as a literal path.
    datasource = str(p[3]).replace("\\", "\\\\")
    file_type, file_path = parse_datasource(datasource)

    rows = [[_strip_string_quotes(cell) for cell in row] for row in p[6]]

    p[0] = (
        f"from app import etl\n"
        f"import pandas as pd\n"
        f"\n"
        f"values = {rows!r}\n"
        f"data = pd.DataFrame(values, columns={p[4]})\n"
        # mode='append' is explicit (not left to etl.load's own default)
        # because that default now means "overwrite" for a flat-file
        # destination (see app.etl.core.load / ILoader.load) - INSERT
        # must always add to whatever is already at the destination, for
        # every destination kind, never replace it.
        f"etl.load(data, '{file_type}', '{file_path}', mode='append')\n"
    )


###########################
# ==== Update STATEMENT ====
###########################
def p_update(p):
    "update : UPDATE DATASOURCE SET assigns where SIMICOLON"

    # Previously p[0] = None unconditionally - UPDATE parsed without error
    # but compiled to no Python code at all, so running it did nothing to
    # any destination (and, since compile_to_python only wraps its result
    # in Success/Failure when parsing_result is not None, calling it on a
    # bare UPDATE/DELETE query didn't even return a Failure - it returned
    # None itself, which crashes on the very first .unwrap()-style call a
    # caller makes against it, same as calling .foo() on None would).
    #
    # Real execution: read the whole table, compute which rows the WHERE
    # clause matches (reusing apply_filtering - the exact same FILTER
    # mechanism SELECT's WHERE already uses, via its .index rather than
    # its rows), assign each SET column's new value onto just those rows,
    # and write the whole (modified) table back with mode='overwrite' -
    # this must overwrite, not append, since `updated_data` here is the
    # complete table (every row, matched or not), not merely the changed
    # subset the way INSERT's `data` is merely the newly added subset.
    datasource = str(p[2]).replace("\\", "\\\\")
    file_type, file_path = parse_datasource(datasource)

    assigns = [(column, _strip_string_quotes(value)) for column, value in p[4]]
    where_clause = p[5]

    assign_lines = "".join(
        f"updated_data.loc[matched_index, {column!r}] = {value!r}\n"
        for column, value in assigns
    )

    p[0] = (
        f"from app import etl\n"
        f"\n"
        f"extracted_data = etl.extract('{file_type}', '{file_path}')\n"
        f"where_tree = {where_clause!r}\n"
        f"if where_tree:\n"
        f"    matched_index = etl.apply_filtering(extracted_data, where_tree).index\n"
        f"else:\n"
        f"    matched_index = extracted_data.index\n"  # no WHERE - every row matches
        f"updated_data = extracted_data.copy()\n"
        f"{assign_lines}"
        f"etl.load(updated_data, '{file_type}', '{file_path}', mode='overwrite')\n"
    )


###########################
# ==== DELETE STATEMENT​​ ====
###########################


def p_delete(p):
    """delete : DELETE FROM DATASOURCE where SIMICOLON
    | DELETE FROM DATASOURCE where"""

    # Known-issue fix: DELETE's grammar used to accept no trailing SIMICOLON
    # at all, unlike select/insert/update (which all require one). That
    # wasn't just a style gap: a WHERE clause ending in a zero-valued
    # decimal with no trailing ';' used to fail to parse due to a lexer bug
    # (see t_FLOATNUMBER's comment in lex.py) precisely because DELETE had
    # no way to end in anything other than that literal. The lexer bug is
    # fixed separately; this grammar change makes DELETE's own trailing ';'
    # optional (rather than required, as in the other statements) so as not
    # to break any existing query that already omits it.
    #
    # Previously p[0] = None unconditionally, for the same reason and
    # with the same consequences as p_update above: DELETE parsed but
    # didn't actually remove anything, and compile_to_python returned a
    # bare None instead of a Success/Failure for it.
    #
    # Real execution: read the whole table, compute which rows the WHERE
    # clause matches (no WHERE at all means every row matches, same as
    # plain "DELETE FROM table" in SQL), keep only the rows that did NOT
    # match, and write the remaining table back with mode='overwrite' -
    # `remaining_data` is the complete surviving table, not a subset to
    # add, so this must replace the destination's contents, not append
    # to them.
    datasource = str(p[3]).replace("\\", "\\\\")
    file_type, file_path = parse_datasource(datasource)

    where_clause = p[4]

    p[0] = (
        f"from app import etl\n"
        f"\n"
        f"extracted_data = etl.extract('{file_type}', '{file_path}')\n"
        f"where_tree = {where_clause!r}\n"
        f"if where_tree:\n"
        f"    matched_index = etl.apply_filtering(extracted_data, where_tree).index\n"
        f"    remaining_data = extracted_data.loc[~extracted_data.index.isin(matched_index)]\n"
        f"else:\n"
        f"    remaining_data = extracted_data.iloc[0:0]\n"  # no WHERE - delete every row
        f"etl.load(remaining_data, '{file_type}', '{file_path}', mode='overwrite')\n"
    )


###########################
# ==== MODEL STATEMENTS ====
###########################

# TRAIN MODEL name ON {src} TARGET col [FEATURES a, b] [USING algo]
#                           [TYPE kind] [TEST_SIZE n] [WHERE ...];
# TEST MODEL name ON {src} [WHERE ...];
# PREDICT MODEL name ON {src} [INTO {dst}] [WHERE ...];
#
# TRAIN/TEST/PREDICT arrive as their own tokens (see lex.py: only as the
# first word of a query). MODEL, TARGET, FEATURES, USING, TYPE and TEST_SIZE
# are NOT tokens - they come through as ordinary identifiers, so columns
# called "target" or "type" keep working elsewhere - and are recognised here
# by their text, like AREA/CIRCLE above. The options therefore parse as a
# generic "word value[, value...]" list (ml_options) that ml_codegen then
# validates per statement, which keeps the grammar free of conflicts with
# the SELECT rules.
#
# The generated script is standalone (pandas + scikit-learn only); see
# app/compiler/ml_codegen.py for why.


def p_ml_statement(p):
    "ml_statement : ml_verb SIMPLE_COLNAME SIMPLE_COLNAME ON DATASOURCE ml_options where SIMICOLON"
    if p[2].lower() != "model":
        raise _syntax_error(
            f"Syntax error at '{p[2]}': expected MODEL, e.g. {p[1].upper()} MODEL name ON {{csv:file.csv}};",
            p,
            2,
        )
    try:
        p[0] = build_ml_code(
            p[1], p[3], parse_datasource(str(p[5])), p[6], p[7]
        )
    except MLCodegenError as error:
        raise _syntax_error(str(error), p, 2)


def p_ml_verb(p):
    """ml_verb : TRAIN
    | TEST
    | PREDICT"""
    p[0] = p[1].lower()


def p_ml_options(p):
    "ml_options : ml_options ml_option"
    p[0] = p[1] + [p[2]]


def p_ml_options_empty(p):
    "ml_options : empty"
    p[0] = []


def p_ml_option(p):
    "ml_option : SIMPLE_COLNAME ml_values"
    p[0] = (p[1].lower(), p[2])


def p_ml_option_into(p):
    "ml_option : INTO DATASOURCE"
    p[0] = ("into", parse_datasource(str(p[2])))


def p_ml_values(p):
    """ml_values : ml_value
    | ml_values COMMA ml_value"""
    p[0] = [p[1]] if len(p) == 2 else p[1] + [p[3]]


def p_ml_value(p):
    """ml_value : SIMPLE_COLNAME
    | AGGREGATION_FUNCTION
    | BRACKETED_COLNAME
    | NUMBER"""
    value = p[1]
    if p.slice[1].type == "AGGREGATION_FUNCTION":
        # A column can be called "size" or "count"; the lexer lower-cases
        # these tokens, so take the text back from the query as written.
        start = p.lexpos(1)
        value = p.lexer.lexdata[start : start + len(value)]
    elif isinstance(value, str) and value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    p[0] = value


##########################
# ====== COMPARISON =======
##########################


def p_logical(p):
    """logical :  EQUAL
    | NOTEQUAL
    | BIGGER_EQUAL
    | BIGGER
    | SMALLER_EQUAL
    | SMALLER"""
    p[0] = p[1]


##########################
# ====== WHERE CLAUSE =====
##########################


def p_where(p):
    "where : WHERE conditions"
    p[0] = p[2]


def p_where_empty(p):
    "where : empty"
    p[0] = None


def p_cond_parens(p):
    "conditions : LPAREN conditions RPAREN"
    p[0] = p[2]


def p_cond_3(p):
    """conditions : conditions AND conditions
    | conditions OR conditions
    | exp LIKE STRING
    | exp logical exp"""
    p[0] = {"type": p[2], "left": p[1], "right": p[3]}


def p_conditions_not(p):
    "conditions : NOT conditions"
    p[0] = {"type": p[1], "operand": p[2]}


##########################
# ========== EXP ==========
##########################


def p_exp(p):
    """exp : column
    | STRING
    | NUMBER
    | arith_expr
    | arith_paren"""

    p[0] = p[1]


##########################
# ========== EXP ==========
##########################


###############################
# ==== ARITHMETIC (known issue #8) ====
###############################
# Known-issue fix: the lexer already emitted PLUS/MINUS/TIMES/DIVIDE/PERCENT
# tokens, but nothing in the grammar ever consumed them, so "price * 2",
# "age + 1" etc. couldn't be written anywhere (SELECT, WHERE, GROUP BY,
# ORDER BY all rejected them).
#
# Scope deliberately left out of this pass (see the Language Guide's Known
# Issues section for the up to date list):
#   - (Parenthesized arithmetic was added later: see p_arith_paren.)
#   - General column aliasing in SELECT ("SELECT price AS p"). Only an
#     arithmetic expression may take an "AS alias" (see columns_base below)
#     - just enough new syntax to name a *computed* column, not a general
#     renaming feature nobody asked for.
#
# Separately, pre-existing and unrelated to this grammar: t_FLOATNUMBER and
# t_NEGATIVE_INTNUMBER (lex.py) both swallow an immediately-adjacent
# leading "+"/"-" into the number token itself (no space required), so
# "price-5" (no space) lexes as [SIMPLE_COLNAME, NEGATIVE_INTNUMBER(-5)] -
# two tokens with no MINUS between them at all - rather than
# [SIMPLE_COLNAME, MINUS, POSITIVE_INTNUMBER(5)]. That means a "-" or "+"
# meant as a binary arithmetic operator needs at least one space before the
# following digit ("price - 5", "price -5" both tokenize correctly;
# "price-5" does not parse as subtraction). This is confirmed and tested
# below rather than changed - lex.py's number-tokenizing rules are already
# flagged fragile by known issue #9's fix ("don't change the order of
# these functions") and reworking them is a separate concern from adding
# arithmetic.
#
# Representation: a tagged dict {"type": "+"|"-"|"*"|"/"|"%", "left": ...,
# "right": ...} - the same shape WHERE's AND/OR/NOT tree already uses, so
# one shared runtime evaluator (etl.helpers.evaluate_expression) handles
# every clause, and the existing alias-normalization code in p_select
# (normalize_condition, which already walks any dict's "left"/"right" keys
# generically) resolves alias.column references inside an arithmetic tree
# for free, with no changes needed there.
#
# arith_expr is built as a standard two-tier precedence grammar (TIMES/
# DIVIDE/PERCENT bind tighter than PLUS/MINUS), but is reachable ONLY by
# way of at least one PLUS/MINUS/TIMES/DIVIDE/PERCENT token - it can never
# reduce from a bare atom alone. That is what lets it appear as a new
# alternative everywhere a bare column is already legal (exp above;
# columns_base, group_columns and custom_column further down) without
# creating a parser ambiguity against those existing bare-column
# alternatives: an input that is just one column/number can only ever be
# reached through the pre-existing alternative, never through arith_expr
# too.
#
# Getting that guarantee right took one false start worth recording: an
# arith_term/arith_expr pair built the usual "term : factor | term op
# factor" way (a trivial pass-through at the base case, same shape as this
# file's own `columns`/`icolumns` list patterns) is individually
# unambiguous, but *purely multiplicative* input ("price * 2", no +/- at
# all) then never reduces to arith_expr: arith_expr only has "arith_term
# PLUS/MINUS arith_term" productions, with no bare passthrough from
# arith_term (adding one back - "arith_expr : arith_term" - would make a
# bare "price" reachable as arith_expr too, since arith_term itself
# trivially reduces from a bare factor; the whole point of these
# nonterminals is that they must not). Confirmed directly: with that
# shape, "WHERE age + 1 == 30" parsed fine but "WHERE price * 2 > 100"
# raised a syntax error.
#
# The fix is to keep arith_factor/arith_term exactly as that familiar
# shape (fine to be "ambiguous with a bare factor" on their own, since
# neither is ever itself exposed to exp/columns_base/etc. - only used as
# an internal building block below) and build the two nonterminals that
# ARE exposed, arith_term_ge1 and arith_expr, so that *every* one of their
# own productions includes a real operator token, with no trivial
# pass-through anywhere in the chain:
#   - arith_term_ge1: a multiplicative chain built only from bare factors,
#     guaranteed to contain at least one TIMES/DIVIDE/PERCENT.
#   - arith_add_operand: a bare factor OR a (guaranteed nontrivial)
#     arith_term_ge1 - these two are disjoint by construction (one has
#     zero operators, the other has >=1), so no ambiguity in which one
#     applies to a given token run.
#   - arith_expr: either a pure arith_term_ge1 (no +/- at all), or a
#     PLUS/MINUS chain of arith_add_operands (guaranteed >=1 +/-) - again
#     disjoint, since only the latter can ever contain a +/- token.
# A column/number run with zero operators can now only ever be reached
# through exp's/columns_base's own separate bare alternatives, never
# through arith_expr - confirmed empirically below for all of
# column-and-literal, pure +/-, pure */ /%, and mixed-precedence cases.
#
# This design does still produce 2 reduce/reduce conflicts (up from the
# pre-existing 10 shift/reduce conflicts this grammar already had before
# any of this file's changes) - both in the same parser state, both only
# for PLUS/MINUS lookahead, choosing between reducing a just-finished
# arith_term_ge1 up to arith_add_operand (continue: a +/- really is next)
# vs. straight to arith_expr (done: no +/- follows). Read directly from
# the rebuilt parser.out, PLY's table resolves this correctly per
# lookahead token in every case - PLUS/MINUS go to arith_add_operand
# (right, since the point is to keep building the chain), every other
# lookahead (comparisons, AND/OR, SIMICOLON/$end, GROUP/ORDER/LIMIT/TAIL,
# RPAREN) goes straight to arith_expr (also right, since there's nothing
# left to extend). Confirmed empirically too: compile_to_python on a
# battery of pure +/-, pure */ /%, and mixed-precedence WHERE expressions,
# inspecting each one's generated FILTER tree directly, shows every case
# groups with the intended precedence and left-associativity (e.g.
# "price - 1 * 2" -> {'-': ['price', {'*': [1, 2]}]}, "price - 2 - 3" ->
# {'-': [{'-': ['price', 2]}, 3]}).


# _arith_expr_display_name lives in app.core.query_utils (imported at the
# top of this file; code-quality scan, item 6/12 moved it there from
# app.etl.helpers to break a circular import - see that module's
# docstring) rather than here, since it's needed at RUNTIME too: GROUP BY
# and ORDER BY's own computed-expression support (further down this file,
# and app.etl.core.transform_select) auto-names a synthetic column the
# exact same way, but only has the bare expr dict to work from at that
# point, no compiler context - one shared implementation avoids the two
# ever silently drifting apart.


def p_arith_factor(p):
    """arith_factor : column
    | NUMBER
    | arith_paren"""
    p[0] = p[1]


def p_arith_paren(p):
    """arith_paren : LPAREN arith_expr RPAREN
    | LPAREN arith_paren RPAREN"""
    # Parenthesised arithmetic: "(a - b) / (a + b)", "price * (1 + tax)".
    # The tree already records the grouping, so the parentheses leave no
    # trace in it. A parenthesised group may be an operand (arith_factor)
    # or, on its own, a whole select item / GROUP BY item / operand of a
    # comparison - those three alternatives are listed where they are used,
    # not through arith_expr, because arith_expr -> arith_paren would clash
    # with "(a + b) + c" (is the group a finished expression or an operand?).
    p[0] = p[2]


def p_arith_term_ge1_base(p):
    """arith_term_ge1 : arith_factor TIMES arith_factor
    | arith_factor DIVIDE arith_factor
    | arith_factor PERCENT arith_factor"""
    p[0] = {"type": p[2], "left": p[1], "right": p[3]}


def p_arith_term_ge1_chain(p):
    """arith_term_ge1 : arith_term_ge1 TIMES arith_factor
    | arith_term_ge1 DIVIDE arith_factor
    | arith_term_ge1 PERCENT arith_factor"""
    p[0] = {"type": p[2], "left": p[1], "right": p[3]}


def p_arith_add_operand(p):
    """arith_add_operand : arith_factor
    | arith_term_ge1"""
    p[0] = p[1]


def p_arith_expr_pure_mul(p):
    """arith_expr : arith_term_ge1"""
    p[0] = p[1]


def p_arith_expr_base(p):
    """arith_expr : arith_add_operand PLUS arith_add_operand
    | arith_add_operand MINUS arith_add_operand"""
    p[0] = {"type": p[2], "left": p[1], "right": p[3]}


def p_arith_expr_chain(p):
    """arith_expr : arith_expr PLUS arith_add_operand
    | arith_expr MINUS arith_add_operand"""
    p[0] = {"type": p[2], "left": p[1], "right": p[3]}
def p_NUMBER(p):
    """NUMBER : NEGATIVE_INTNUMBER
    | POSITIVE_INTNUMBER
    | FLOATNUMBER"""
    p[0] = p[1]


###########################
# ======== Distinct ========
###########################


def p_distinct(p):
    """distinct : DISTINCT"""
    p[0] = True


def p_distinct_empty(p):
    """distinct : empty"""
    p[0] = False


###########################
# ======== COLUMNS =========
###########################
def p_column(p):
    """column : COLNUMBER
    | BRACKETED_COLNAME
    | SIMPLE_COLNAME"""
    c = str(p[1])
    if c.startswith("[") and c.endswith("]") and not c[1:-1].isdigit():
        c = c[1:-1]
    p[0] = c


def p_column_qualified(p):
    """column : SIMPLE_COLNAME DOT SIMPLE_COLNAME
    | SIMPLE_COLNAME DOT BRACKETED_COLNAME"""
    # table_alias.column_name, e.g. "A.firstname" — resolved later against
    # the join's alias map in p_select / normalize_column.
    name = str(p[3])
    if name.startswith("[") and name.endswith("]") and not name[1:-1].isdigit():
        name = name[1:-1]
    p[0] = f"{p[1]}.{name}"


def p_columns(p):
    """columns : columns COMMA columns"""
    p[0] = []
    p[0].extend(p[1])
    p[0].extend(p[3])


def p_columns_base(p):
    """columns : column
    | aggregation_function"""
    p[0] = [p[1]]


def p_columns_computed_named(p):
    """columns : arith_expr AS SIMPLE_COLNAME"""
    # Known-issue fix (#8): a computed column needs a name to be usable at
    # all - there was no column-aliasing syntax anywhere in SELECT before
    # this ("AS" only existed for naming a *table* source, e.g.
    # "FROM {csv:...} AS A"), so "AS <alias>" is now accepted here too,
    # deliberately only after an arithmetic expression (not after a bare
    # column - that would be a general renaming feature nobody asked for,
    # a separate concern from adding arithmetic).
    #
    # Tagged as a 3-tuple ("__expr__", tree, alias) specifically to stay
    # distinguishable from aggregation_function's own 2-tuple
    # (func, col_ref) - both normalize_column (yacc.py, join-alias
    # resolution) and transform_select (app/etl/core.py, which materializes
    # this into a real column before the rest of its - unmodified -
    # COLUMNS/GROUP/aggregation logic runs) branch on this marker.
    p[0] = [("__expr__", p[1], p[3])]


def p_columns_computed_paren_named(p):
    """columns : arith_paren AS SIMPLE_COLNAME"""
    p[0] = [("__expr__", p[1], p[3])]


def p_columns_computed_unnamed(p):
    """columns : arith_expr
    | arith_paren"""
    # The known issue's own examples ("price * 2", "age + 1") show no "AS
    # alias" at all, so a bare computed column (no explicit name) is
    # supported too, auto-named the same way aggregation_function already
    # names its own result columns (f"{func}_{column}") - here via
    # _arith_expr_display_name, a deterministic, readable stringification
    # of the expression tree (e.g. "price_times_2"). No ambiguity against
    # the `columns : column` alternative above: arith_expr can never
    # reduce from a bare atom alone (see the arith_expr comment block
    # above exp), so a single bare column is only ever reached that other
    # way, never this one.
    p[0] = [("__expr__", p[1], _arith_expr_display_name(p[1]))]


def p_aggregation_function(p):
    """aggregation_function : AGGREGATION_FUNCTION LPAREN column RPAREN
    | AGGREGATION_FUNCTION LPAREN TIMES RPAREN"""
    p[0] = (p[1], p[3])
    if p[3] == "*" and p[1] != "size":
        raise ParserError(
            f"Syntax error: You cannot use * with aggregation functions except SIZE(*)",
            "*",
            -1,
            -1,
        )


###########################
# ===== SELECT COLUMNS​​ =====
###########################


def p_select_columns_all(p):
    "select_columns : TIMES"
    p[0] = "__all__"


def p_select_columns(p):
    "select_columns : columns"
    p[0] = p[1]


###########################
# ========= Into ===========
###########################


def p_into_statement(p):
    "into_statement : INTO DATASOURCE"
    p[0] = p[2]


def p_into_statement_empty(p):
    "into_statement : empty"


###########################
# ======= Group by =========
###########################
def p_group(p):
    """group : GROUP BY group_columns"""
    p[0] = p[3]


def p_group_empty(p):
    """group : empty"""
    p[0] = None


def p_group_columns_list(p):
    """group_columns : group_columns COMMA group_columns"""
    p[0] = []
    p[0].extend(p[1])
    p[0].extend(p[3])


def p_group_columns_base(p):
    """group_columns : column"""
    # A dedicated nonterminal rather than reusing icolumns (below) directly
    # - icolumns is also INSERT's own column-list nonterminal
    # ("INSERT INTO t (col1, col2) VALUES (...)"), and GROUP BY's own
    # arithmetic alternative just below has no business being legal there
    # too.
    p[0] = [p[1]]


def p_group_columns_computed(p):
    """group_columns : arith_expr
    | arith_paren"""
    # Known-issue fix (#8): GROUP BY an arithmetic expression (e.g.
    # "GROUP BY price * 2"). Left as a bare dict tree here, same
    # representation WHERE/SELECT already use - app.etl.core.transform_select
    # materializes it into a real, synthetically-named column before
    # group_by_columns_names/apply_groupby/apply_groupby_with_order ever
    # run, so none of that existing code needs to change. No ambiguity
    # against the plain `column` alternative above: arith_expr can never
    # reduce from a bare atom alone.
    p[0] = [p[1]]


###########################
# ======= Order by =========
###########################
def p_simple_column_name(p):
    """simple_column_name : SIMPLE_COLNAME"""
    p[0] = ColumnNameNode(str(p[1]))


def p_simple_column_name_qualified(p):
    """simple_column_name : SIMPLE_COLNAME DOT SIMPLE_COLNAME
    | SIMPLE_COLNAME DOT BRACKETED_COLNAME"""
    # table_alias.column_name in ORDER BY, e.g. "ORDER BY B.temperature DESC".
    # Stored the same way p_column_qualified stores it for SELECT/GROUP BY
    # ("alias.name"), so it goes through the same normalize_column/
    # resolve_col runtime-resolution path in p_select.
    name = str(p[3])
    if name.startswith("[") and name.endswith("]") and not name[1:-1].isdigit():
        name = name[1:-1]
    p[0] = ColumnNameNode(f"{p[1]}.{name}")


def p_bracketed_column_name(p):
    """bracketed_column_name : BRACKETED_COLNAME"""
    token = str(p[1])
    # to remove the scare brackets token[1:-1]
    p[0] = ColumnNameNode(token[1:-1])


def p_column_index(p):
    """column_index : COLNUMBER"""
    token = str(p[1])
    # to remove the scare brackets token[1:-1] and cast the str to int
    index = int(token[1:-1])

    p[0] = ColumnIndexNode(index=index)


def p_custom_column(p):
    """custom_column : bracketed_column_name
    | simple_column_name
    | column_index"""
    p[0] = p[1]


def p_custom_column_computed(p):
    """custom_column : arith_expr
    | arith_paren"""
    # Known-issue fix (#8, ORDER BY clause): "ORDER BY price * quantity".
    # Safe to add alongside the plain-column alternatives above with no new
    # ambiguity, for the same reason as columns_computed_unnamed/
    # group_columns_computed further up: arith_expr is "guaranteed
    # non-trivial" (it can never reduce from a bare column/NUMBER alone, it
    # always consumes >=1 +-*/% operator), so it can never be confused with
    # simple_column_name/column_index/bracketed_column_name.
    p[0] = ExpressionNode(expr=p[1])


def p_custom_aggregation_column(p):
    """custom_aggregation_column : AGGREGATION_FUNCTION LPAREN custom_column RPAREN
    | AGGREGATION_FUNCTION LPAREN TIMES RPAREN"""
    function = str(p[1])
    column = p[3]
    if function == "size" and column == "*":
        column = ColumnNameNode("*")
    p[0] = AggregationNode(function, column)


def p_order_by_param(p):
    """order_by_param : custom_aggregation_column way
    | custom_column way"""
    sorting_way: SortingWay = p[2]
    parameter = p[1]
    p[0] = OrderByParameter(parameter=parameter, way=sorting_way)


def p_order_by_parameters_base(p):
    """order_by_parameters : order_by_param"""
    p[0] = list[OrderByParameter]([p[1]])


def p_order_by_parameters(p):
    """order_by_parameters : order_by_parameters COMMA order_by_parameters"""
    params_list = list[OrderByParameter]()
    params_list.extend(p[1])
    params_list.extend(p[3])
    p[0] = params_list


def p_order(p):
    """order : ORDER BY order_by_parameters"""
    p[0] = OrderByNode(parameters=p[3])


def p_order_empty(p):
    "order : empty"
    p[0] = None


def p_way_asc(p):
    """way : ASC
    | empty"""
    p[0] = SortingWay.ASC


def p_way_desc(p):
    "way : DESC"
    p[0] = SortingWay.DESC


###########################
# ========= Limit & Tail ==========
###########################


def p_limit_or_tail(p):
    """limit_or_tail : LIMIT POSITIVE_INTNUMBER
    | TAIL POSITIVE_INTNUMBER"""
    p[0] = (p[1], p[2])


def p_limit_or_tail_empty(p):
    """limit_or_tail : empty"""
    p[0] = None


###########################
# ========= VALUES​ =========
###########################


def p_value(p):
    """value : STRING
    | NUMBER"""

    p[0] = p[1]


def p_values(p):
    "values : values COMMA values"
    p[0] = []
    p[0].extend(p[1])
    p[0].extend(p[3])


###########################
# ===== INSERT VALUES​ ======
###########################


def p_values_end(p):
    "values : value"
    p[0] = [p[1]]


def p_single_values(p):
    "single_values : LPAREN values RPAREN"
    p[0] = p[2]


def p_insert_values(p):
    "insert_values : insert_values COMMA insert_values"
    p[0] = []
    p[0].extend(p[1])
    p[0].extend(p[3])


def p_insert_values_end(p):
    "insert_values : single_values"
    p[0] = [p[1]]


###########################
# ===== Insert Columns​​ =====
###########################


def p_icolumn(p):
    "icolumn : LPAREN icolumns RPAREN"
    p[0] = p[2]


def p_icolumn_empty(p):
    "icolumn : empty"
    p[0] = None


def p_icolumns(p):
    """icolumns : icolumns COMMA icolumns"""
    p[0] = []
    p[0].extend(p[1])
    p[0].extend(p[3])


def p_icolumns_base(p):
    """icolumns : column"""
    p[0] = [p[1]]


###########################
# ==== ASSIGNS STATEMENT​​ ===
###########################


def p_assign(p):
    "assign : column EQUAL value"
    p[0] = (p[1], p[3])


def p_assigns(p):
    "assigns : assign COMMA assigns"
    # list.extend() mutates in place and returns None, so this used to set
    # p[0] to None - silently - whenever SET had more than one assignment
    # (e.g. "SET a = 1, b = 2"), discarding every assign after the first.
    # Confirmed directly: a two-column SET compiled without error but
    # p[0] (the whole assigns list UPDATE's codegen depends on) came back
    # None instead of the expected [(col1, val1), (col2, val2)].
    p[0] = [p[1]] + p[3]


def p_assigns_end(p):
    "assigns : assign"
    p[0] = [p[1]]
