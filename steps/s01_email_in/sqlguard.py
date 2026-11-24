# Step 1 · Email in: lets only a single SELECT / WITH statement reach the source database.
# Input -> output: SQL text -> accepted or refused.
# Called by: s01_email_in/export.py.
"""Only a single SELECT / WITH statement may reach the source database.

Defence in depth: the connection is also read-only (`export.open_source`). The check takes out
comments, string literals and quoted identifiers in one pass (leftmost wins, so a `--` inside a
literal is not a comment), then requires one statement starting with SELECT or WITH and no
write or session keyword anywhere (Postgres allows `WITH … INSERT`). What runs is the text
without its comments.

Refused outright, because the pass would read them differently from the database and so could
hide a second statement: dollar-quoted strings, escape strings (`E'…'`) and a quote inside a
`[bracketed]` name. A name holding two `$` (`a$b$c`) looks like a dollar quote and is refused
too; one `$` is fine.
"""

import re

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")
_TOKENS = re.compile(
    r"(?P<escape>(?<![A-Za-z_])[eE]')|(?P<dollar>\$\w*\$)"
    r"|(?P<quoted>'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\")"
    r"|(?P<bracket>\[[^\]]*\])"  # SQL Server names; an array subscript elsewhere
    r"|(?P<comment>--[^\n\r]*|/\*.*?\*/)",
    re.S,
)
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


def _bare(match: re.Match[str]) -> str:
    """What a literal, quoted name or comment becomes in the checked text; refuses the rest."""
    if match.lastgroup in ("escape", "dollar"):
        raise UnsafeSqlError("dollar-quoted and escape strings are not allowed")
    if match.lastgroup == "bracket" and ("'" in match.group() or '"' in match.group()):
        raise UnsafeSqlError("a quote inside a [bracketed] name is not allowed")
    return " " if match.lastgroup == "comment" else " '' "


def _without_comment(match: re.Match[str]) -> str:
    return " " if match.lastgroup == "comment" else match.group()


def check_select(sql: str) -> str:
    """Return the statement without its comments and trailing ';', or raise UnsafeSqlError."""
    bare = _TOKENS.sub(_bare, sql).strip()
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
    cleaned = _TOKENS.sub(_without_comment, sql).strip()
    return cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned


def view_query(view: str) -> str:
    """`SELECT * FROM <view>` for a plain (optionally schema-qualified) view name."""
    if not IDENTIFIER.match(view):
        raise UnsafeSqlError("a view must be a plain name such as schema.view_name")
    return f"SELECT * FROM {view}"  # noqa: S608 - name checked against IDENTIFIER
