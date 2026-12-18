import re

from ply.lex import TOKEN

from app.core.errors import LexerError

# region Equality operator: accept either spelling, normalize to one value
#
# This token's regex accepts both "==" and "=" (SQL's own equality
# operator is a bare "="), but it used to be a plain string rule
# (t_EQUAL = r"==|="), which leaves t.value as whatever text was actually
# matched - "==" or "=" verbatim. p_logical (yacc.py) passes that raw
# value straight through as a WHERE condition's operator (its "type"),
# and apply_filtering (app/etl/helpers.py) only has a branch for "==" -
# there is no "=" branch - so a condition written with a bare "=" doesn't
# match any of apply_filtering's if/elif checks and falls through to
# returning the data completely unfiltered. Confirmed directly:
# "WHERE age = 30" parsed and ran without error but returned every row,
# as if there were no WHERE clause at all, while the equivalent
# "WHERE age == 30" filtered correctly.
#
# A function rule (unlike a plain string rule) lets this normalize
# t.value to the one spelling apply_filtering actually recognizes,
# whichever text matched - fixing every consumer of this token's value at
# its single source instead of only the one call site that happened to
# be found first. This is safe to move ahead of the plain string rules
# below: PLY tries every function rule, in file-definition order, before
# any string rule, but "=" doesn't overlap with any other token's pattern
# here (none of PLUS/MINUS/TIMES/DIVIDE/PERCENT/parens/NOTEQUAL/
# BIGGER(_EQUAL)/SMALLER(_EQUAL) can start with "="), so this rule can
# only ever match text no other rule would have claimed anyway.
@TOKEN(r"==|=")
def t_EQUAL(t):
    t.value = "=="
    return t


# endregion


# To handle reserved words
reserved = [
    "SELECT",
    "FROM",
    "INTO",
    "WHERE",
    "LIKE",
    "INSERT",
    "AND",
    "ORDER",
    "GROUP",
    "OR",
    "NOT",
    "DISTINCT",
    "BY",
    "ASC",
    "DESC",
    "LIMIT",
    "TAIL",
    "VALUES",
    "UPDATE",
    "SET",
    "DELETE",
    "AS",
    "JOIN",
    "INNER",
    "LEFT",
    "RIGHT",
    "FULL",
    "OUTER",
    "ON",
]
tokens = [
    "FLOATNUMBER",
    "NEGATIVE_INTNUMBER",
    "POSITIVE_INTNUMBER",
    "PLUS",
    "MINUS",
    "TIMES",
    "DIVIDE",
    "PERCENT",
    "LPAREN",
    "RPAREN",
    "SIMPLE_COLNAME",
    "BRACKETED_COLNAME",
    "COLNUMBER",
    "DATASOURCE",
    "EQUAL",
    "NOTEQUAL",
    "BIGGER_EQUAL",
    "BIGGER",
    "SMALLER_EQUAL",
    "SMALLER",
    "SIMICOLON",
    "COMMA",
    "STRING",
    "PATTERN",
    "AGGREGATION_FUNCTION",
    "DOT",
    # Statement-start keywords of the model commands (see the region above
    # t_SIMPLE_COLNAME). Not in `reserved` on purpose: they are only ever
    # produced for the first word of a query.
    "TRAIN",
    "TEST",
    "PREDICT",
] + reserved

# Regular expression rules for simple tokens
t_PLUS = r"\+"
t_MINUS = r"-"
t_TIMES = r"\*"
t_DIVIDE = r"/"
t_PERCENT = r"%"
t_LPAREN = r"\("
t_RPAREN = r"\)"
t_NOTEQUAL = r"<>|!="
t_BIGGER_EQUAL = r">="
t_BIGGER = r">"
t_SMALLER_EQUAL = r"<="
t_SMALLER = r"<"
t_SIMICOLON = r";"
t_COMMA = r","
t_DOT = r"\."

# ignored characters
t_ignore = " \t"  # Spaces and tabs


t_ignore_COMMENT = r"/\*([^*]|\*(?!/))*\*/"  # Comment


digit = r"([0-9])"
nondigit = r"([_A-Za-z])"
# the next pattern not enforce full match
bracketed_identifier = r"\[([_A-Za-z][ _A-Za-z0-9]*)\]"
simple_identifier = r"(" + nondigit + r"(" + digit + r"|" + nondigit + r")*)"

agg_functions = [
    "sum",  # Sum of values
    "mean",  # Average (mean) of values
    "median",  # Median of values
    "min",  # Minimum value
    "max",  # Maximum value
    "count",  # Count of non-null values
    "nunique",  # Number of unique values
    "std",  # Standard deviation
    "var",  # Variance of values
    "first",  # First value in the group
    "last",  # Last value in the group
    "prod",  # Product of values
    "sem",  # Standard error of the mean
    "size",  # Size of the group
    "quantile",  # Quantile (requires a parameter, e.g., q=0.25)
]
aggregation_re = r"\b(?:(?![\{\[])(?:" + "|".join(agg_functions) + r")\b(?![\}\]]))"
# r"\b(?:" + "|".join(agg_functions) + r")\b"


# the next line is commented to not include [column number]
# simple_identifier = simple_identifier + r"|" + r"\[" + digit + r"+\]"


# region this code to not conflict with SIMPE_COLNAME
#
# PLY tries function-based token rules in the order they are defined in this
# file (not by longest match), using re.match (anchored only at the start,
# not the end) at the current lexer position. Every reserved-word rule below
# is defined before t_SIMPLE_COLNAME, so for an identifier that merely
# *starts with* a reserved word - e.g. a column/table named "selected",
# "description", "order_id", "update_time", "joint_account" - the keyword
# rule used to match just its own literal letters ("select", "desc",
# "order", "update", "join") and win, splitting the rest of the identifier
# ("ed", "ription", "_id", "_time", "t_account") off into a second,
# unrelated SIMPLE_COLNAME token, instead of the whole thing being
# recognized as a single identifier.
#
# The `\b` (word-boundary) suffix on each pattern fixes this: it requires
# that the character right after the keyword NOT be another identifier
# character (letter/digit/underscore), so "select " or "select;" still
# tokenize as SELECT, but "selected" now correctly falls through to
# t_SIMPLE_COLNAME instead of being chopped up. This mirrors the boundary
# anchoring `aggregation_re` already uses further down for the same reason.
@TOKEN(r"select\b")
def t_SELECT(t):
    return t


@TOKEN(r"distinct\b")
def t_DISTINCT(t):
    return t


@TOKEN(r"from\b")
def t_FROM(t):
    return t


@TOKEN(r"into\b")
def t_INTO(t):
    return t


@TOKEN(r"group\b")
def t_GROUP(t):
    return t


@TOKEN(aggregation_re)
def t_AGGREGATION_FUNCTION(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"order\b")
def t_ORDER(t):
    return t


@TOKEN(r"by\b")
def t_BY(t):
    return t


@TOKEN(r"where\b")
def t_WHERE(t):
    return t


@TOKEN(r"like\b")
def t_LIKE(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"not\b")
def t_NOT(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"and\b")
def t_AND(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"or\b")
def t_OR(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"insert\b")
def t_INSERT(t):
    return t


@TOKEN(r"values\b")
def t_VALUES(t):
    return t


@TOKEN(r"update\b")
def t_UPDATE(t):
    return t


@TOKEN(r"set\b")
def t_SET(t):
    return t


@TOKEN(r"delete\b")
def t_DELETE(t):
    return t


@TOKEN(r"desc\b")
def t_DESC(t):
    return t


@TOKEN(r"asc\b")
def t_ASC(t):
    return t


@TOKEN(r"limit\b")
def t_LIMIT(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"tail\b")
def t_TAIL(t):
    t.value = t.value.lower()
    return t


@TOKEN(r"as\b")
def t_AS(t):
    return t


@TOKEN(r"join\b")
def t_JOIN(t):
    return t


@TOKEN(r"inner\b")
def t_INNER(t):
    return t


@TOKEN(r"left\b")
def t_LEFT(t):
    return t


@TOKEN(r"right\b")
def t_RIGHT(t):
    return t


@TOKEN(r"full\b")
def t_FULL(t):
    return t


@TOKEN(r"outer\b")
def t_OUTER(t):
    return t


@TOKEN(r"on\b")
def t_ON(t):
    return t


# endregion


# region TRAIN / TEST / PREDICT: keywords only as the first word of a query
#
# "test", "train" and "predict" are ordinary words that real tables have
# columns called, so unlike SELECT/FROM/... they cannot be reserved
# everywhere - making them reserved would stop "SELECT test FROM ..." from
# parsing, the same trap the \b fix above removed for "selected"/"description".
# They are only meaningful as the very first word of a statement (the model
# commands are standalone statements, never part of a SELECT), and a column
# name can never be in that position, so the identifier rule below retypes
# one of them only when nothing but whitespace and comments comes before it.
# Everywhere else the word stays a plain SIMPLE_COLNAME. The other words of
# those statements (MODEL, TARGET, FEATURES, USING, TYPE, TEST_SIZE) are not
# keywords at all; app.compiler.yacc recognises them by their text, the same
# way it recognises AREA and CIRCLE.
_MODEL_STATEMENT_KEYWORDS = {"train": "TRAIN", "test": "TEST", "predict": "PREDICT"}
_COMMENT = re.compile(r"/\*([^*]|\*(?!/))*\*/")


def _is_first_word(text, position):
    return not _COMMENT.sub("", text[:position]).strip()


# endregion


@TOKEN(simple_identifier)
def t_SIMPLE_COLNAME(t):
    keyword = _MODEL_STATEMENT_KEYWORDS.get(t.value.lower())
    if keyword and _is_first_word(t.lexer.lexdata, t.lexpos):
        t.type = keyword
    return t


@TOKEN(bracketed_identifier)
def t_BRACKETED_COLNAME(t):
    return t


@TOKEN(r"\[\d+\]")
def t_COLNUMBER(t):
    return t


@TOKEN(r'"([^"\n])*"')
def t_STRING(t):
    t.value = str(t.value)
    return t


# region Numbers RE
# ! Don't Change the order of these functions due not cause a conflict in the lexer


# Known-issue fix: a zero-valued decimal (0.0, 0.00, +0.0, ...) at the very
# end of a query used to mis-tokenize into two separate tokens - e.g.
# "WHERE age = 0.0" (no trailing ';') produced POSITIVE_INTNUMBER(0) followed
# by a stray FLOATNUMBER(0.0), instead of one FLOATNUMBER(0.0) token - which
# then failed to parse. Confirmed this only happened at the literal end of
# the whole query text (or just before a trailing newline), never mid-query
# (e.g. "WHERE age = 0.0;" already tokenized correctly as a single
# FLOATNUMBER(0.0)); DELETE is the statement most exposed to this, since its
# grammar accepts no trailing SIMICOLON.
#
# Root cause: this regex used to carry a negative lookahead,
# `(?!0(\.0+)?$)`, meant to keep FLOATNUMBER from ever matching an all-zero
# decimal value. But PLY builds one master regex and matches it against the
# *entire* remaining lexer buffer at the current position, so "$" in a
# lookahead anchors to the end of the whole query, not to the end of
# whatever this token would consume - the lookahead only ever fired when the
# zero happened to sit at the true end of input. There it blocked
# FLOATNUMBER's full-token match but did not stop the lexer from then
# matching a bare "0" as POSITIVE_INTNUMBER and re-trying FLOATNUMBER on the
# leftover ".0", producing two tokens. The lookahead was also inconsistent
# even at EOF - e.g. "00.0" was never blocked by it in the first place - so
# it did not reliably achieve its own stated goal. Removing it makes
# zero-valued decimals tokenize the same single-FLOATNUMBER way everywhere,
# matching how they already behaved anywhere but the very end of a query.
@TOKEN(r"[+-]?(\d+\.\d*|\.\d+)")
def t_FLOATNUMBER(t):
    t.value = float(t.value)
    return t


# this re will exclude 0
@TOKEN(r"-[1-9]\d*")
def t_NEGATIVE_INTNUMBER(t):
    t.value = int(t.value)
    return t


# this re will include 0 and + is optional
@TOKEN(r"\+?\d+")
def t_POSITIVE_INTNUMBER(t):
    t.value = int(t.value)
    return t


# endregion


@TOKEN(r"\{[^{}]+\}")
def t_DATASOURCE(t):
    t.value = str(t.value[1:-1])
    return t


@TOKEN(r"\n+")
def t_newline(t):
    t.lexer.lineno += len(t.value)


# Error handling rule
def t_error(t):
    value, line_number, position = t.value[0], t.lineno, t.lexpos
    t.lexer.skip(1)
    raise LexerError(value, line_number, position)
