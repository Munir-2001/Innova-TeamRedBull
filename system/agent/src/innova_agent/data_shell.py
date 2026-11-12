"""`make data-shell`: look at the tables in DATA_DIR, read-only (docs/setup.md §4b).

An in-memory DuckDB with:
- the analytics store attached READ_ONLY as `store` (`store.<table>`), when present;
- one view per contract parquet file (`po_lines`, `delay_events`, ...), when present.

Read-only four times over: the machine lock runs first (a laptop opens synthetic data only),
the store is attached READ_ONLY, file access is limited to DATA_DIR and then locked, and every
statement must pass `sqlguard.check_select` (one SELECT / WITH; no COPY, INTO, ATTACH, SET...).
Nothing is logged; results go to the terminal only.
"""

import re
import sys
from collections.abc import Iterable
from pathlib import Path

import duckdb

from innova_agent.machine import ensure_package_allowed, ensure_store_allowed
from innova_agent.whereami import ANALYTICS_DB
from steps.shared.contract import schema as cs
from steps.shared.nightly.sqlguard import UnsafeSqlError, check_select

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HELP = (
    "SELECT / WITH only, end with ';'. Meta: .tables  .schema <name>  .quit\n"
    "Contract tables are views (po_lines, ...); the analytics store is `store.<table>`."
)


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def open_data(data_dir: Path) -> duckdb.DuckDBPyConnection:
    """The read-only connection over `data_dir` (raises MachineLockError on a laptop + real).

    The folder is resolved first: the nightly's `current` is a symlink, and DuckDB's
    allowed_directories compares the paths as written.
    """
    data_dir = data_dir.resolve()
    store = data_dir / ANALYTICS_DB
    contract = data_dir / cs.CONTRACT_DIR
    if not store.is_file() and not contract.is_dir():
        raise FileNotFoundError(f"no {ANALYTICS_DB} and no {cs.CONTRACT_DIR}/ in {data_dir}")
    if store.is_file():
        ensure_store_allowed(data_dir)
    if contract.is_dir():
        ensure_package_allowed(data_dir)
    con = duckdb.connect(":memory:")
    if store.is_file():
        con.execute(f"ATTACH {_quote(store)} AS store (READ_ONLY)")
    for parquet in sorted(contract.glob("*.parquet")) if contract.is_dir() else []:
        if NAME.match(parquet.stem):
            source = f"read_parquet({_quote(parquet)})"
            con.execute(f"CREATE VIEW {parquet.stem} AS SELECT * FROM {source}")  # noqa: S608 - stem matches NAME
    con.execute(f"SET allowed_directories = [{_quote(data_dir)}]")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    rows = con.execute(
        "SELECT CASE WHEN database_name = 'memory' THEN table_name"
        " ELSE database_name || '.' || table_name END"
        " FROM (SELECT database_name, view_name AS table_name"
        " FROM duckdb_views() WHERE NOT internal"
        " UNION ALL SELECT database_name, table_name FROM duckdb_tables())"
        " ORDER BY 1"
    ).fetchall()
    return [str(r[0]) for r in rows]


def run(con: duckdb.DuckDBPyConnection, text: str) -> str:
    """One command or statement -> the text to print (refusals included, never raised)."""
    text = text.strip()
    if text == ".tables":
        return "\n".join(tables(con))
    if text.startswith(".schema"):
        name = text.removeprefix(".schema").strip()
        if name not in tables(con):
            return f"unknown table: {name!r} (see .tables)"
        rows = con.execute(f"DESCRIBE {name}").fetchall()  # name is one of tables()
        return "\n".join(f"{r[0]}  {r[1]}" for r in rows)
    try:
        sql = check_select(text)
    except UnsafeSqlError as exc:
        return f"refused: {exc}"
    try:
        return str(con.sql(sql))
    except duckdb.Error as exc:
        return f"error: {exc}"


def statements(lines: Iterable[str]) -> Iterable[str]:
    """Meta commands one per line; SQL accumulated until a line ends with ';'."""
    buffer: list[str] = []
    for line in lines:
        if not buffer and line.strip().startswith("."):
            yield line.strip()
            continue
        buffer.append(line)
        if line.rstrip().endswith(";"):
            yield "\n".join(buffer)
            buffer = []
    if "".join(buffer).strip():
        yield "\n".join(buffer)


def _prompt() -> Iterable[str]:
    while True:
        try:
            yield input("data> ")
        except EOFError:
            return


def shell(data_dir: Path, sql: str | None = None) -> int:
    con = open_data(data_dir)
    if sql is not None:
        out = run(con, sql)
        print(out)
        return 1 if out.startswith(("refused:", "error:")) else 0
    print(f"{data_dir} (read-only). {HELP}")
    for item in statements(_prompt() if sys.stdin.isatty() else sys.stdin):
        if item in (".quit", ".exit"):
            break
        print(run(con, item))
    return 0
