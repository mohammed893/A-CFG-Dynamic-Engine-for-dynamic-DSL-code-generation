"""
Tidy a query's layout without changing what it means.

The Compile button re-indents the query with sqlparse. sqlparse knows
nothing about this language's {type:path} datasource literals, so it treated
words inside a path as SQL keywords and broke the path across lines:
"{csv:/My Files/and or/data.csv}" came back with newlines inside it, and
the query then failed. Datasource literals and string literals are therefore
swapped out for placeholders while sqlparse runs, and put back untouched.

"AREA name = ...;" definitions are not SQL at all - sqlparse put every
coordinate on a line of its own - so those before the query are kept as
written and only the query after them is tidied.
"""

import re

import sqlparse

# Comments are matched only so that a quote or brace written inside one is
# not taken for the start of a literal; they are left in place.
_LITERALS = re.compile(r'(/\*.*?\*/)|\{[^{}]*\}|"[^"\n]*"', re.DOTALL)

# The area definitions (and any comments among them) at the top of a query.
_DEFINITIONS = re.compile(
    r"(?:(?:\s|/\*.*?\*/)*(?i:area)\s+\w+\s*=[^;{}]*;)+", re.DOTALL
)


def format_query(query: str) -> str:
    definitions = _DEFINITIONS.match(query)
    if definitions:
        head = definitions.group(0).strip()
        rest = query[definitions.end() :].strip()
        return f"{head}\n{_tidy(rest)}" if rest else head
    return _tidy(query)


def _tidy(query: str) -> str:
    saved = []

    def stash(match):
        if match.group(1):
            return match.group(0)
        saved.append(match.group(0))
        return f"__qf_literal_{len(saved) - 1}__"

    masked = _LITERALS.sub(stash, query)
    formatted = sqlparse.format(masked, reindent=True, strip_whitespace=True)
    for number, literal in enumerate(saved):
        formatted = formatted.replace(f"__qf_literal_{number}__", literal)
    return formatted
