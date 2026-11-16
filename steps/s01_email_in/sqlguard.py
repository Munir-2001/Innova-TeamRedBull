# Step 1 · Email in: lets only a single SELECT / WITH statement reach the source database.
# Input -> output: SQL text -> accepted or refused.
# Called by: s01_email_in/export.py.
"""Only a single SELECT / WITH statement may reach the source database.

Defence in depth: the connection is also read-only (`export.open_source`). The check strips
comments, string literals and quoted identifiers, then requires one statement starting with
SELECT or WITH and no write or session keyword anywhere (Postgres allows `WITH … INSERT`).
"""

import re

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
_LITERALS = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|\[[^\]]*\]")
FORBIDDEN = frozenset(
    [
        "insert",
        "update",
        "delete",
        "merge",
        "upsert",
        "create",
        "drop",
        "alter",
        "truncate",
        "grant",
        "revoke",
        "copy",
        "attach",
        "detach",
        "export",
        "import",
        "install",
        "load",
        "pragma",
        "set",
        "reset",
        "call",
        "exec",
        "execute",
        "vacuum",
        "checkpoint",
        "lock",
        "refresh",
        "begin",
        "commit",
        "rollback",
        "savepoint",
        "into",
    ]
)  # `replace(` is a common string function; `REPLACE INTO` is caught by `into`


class UnsafeSqlError(ValueError):
    """The SQL is not a single read-only SELECT/WITH statement."""


def check_select(sql: str) -> str:
    """Return the statement without a trailing ';', or raise UnsafeSqlError."""
    text = _COMMENTS.sub(" ", sql)
    bare = _LITERALS.sub(" '' ", text).strip()
    if bare.endswith(";"):
        bare = bare[:-1].rstrip()
    if not bare:
        raise UnsafeSqlError("empty SQL")
    if ";" in bare:
        raise UnsafeSqlError("more than one statement")
    words = re.findall(r"[A-Za-z_]+", bare.lower())
    if words[0] not in ("select", "with"):
        raise UnsafeSqlError("the statement must start with SELECT or WITH")
    bad = sorted(set(words) & FORBIDDEN)
    if bad:
        raise UnsafeSqlError(f"keywords not allowed in a read-only query: {bad}")
    cleaned = _COMMENTS.sub(" ", sql).strip()
    return cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned


def view_query(view: str) -> str:
    """`SELECT * FROM <view>` for a plain (optionally schema-qualified) view name."""
    if not IDENTIFIER.match(view):
        raise UnsafeSqlError("a view must be a plain name such as schema.view_name")
    return f"SELECT * FROM {view}"  # noqa: S608 - name checked against IDENTIFIER
