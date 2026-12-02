# Step 1 · Email in: builds the contract package from read-only ERP and Cyberplan views.
# Input -> output: SELECT-only source views -> parquet tables + MANIFEST.json.
# Called by: innova_agent/nightly/runner.py (make nightly STEPS=export).
"""Step 1, `export`: the contract package from read-only views of the source database.

Per contract table the config names a view (`SELECT * FROM view`) or one SELECT/WITH statement
that yields the table's columns (extra columns are ignored). The source is opened read-only:
DuckDB with `read_only=True`; Postgres with `SET TRANSACTION READ ONLY`; SQLite with
`PRAGMA query_only`; any other dialect only when the config states the login is SELECT-only. The
transaction is always rolled back. The package is written next to the old one and checked with
the contract reader before the runner switches to it.
"""

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, make_url

from innova_agent.machine import ensure_allowed
from steps.s01_email_in.package import write_package
from steps.s01_email_in.sqlguard import check_select, view_query
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.nightly.config import ExportConfig, SourceConfig, TableQuery

Rows = tuple[list[str], Sequence[Sequence[Any]]]
Fetch = Callable[[str], Rows]
# The SQL goes to the driver as written, with no parameter list: a `%` (LIKE) is never a
# placeholder (psycopg would read it as one when an empty parameter tuple is passed).
RAW_SQL = {"no_parameters": True}


class ExportError(ValueError):
    """The source or a table query does not fit the contract. Names only, never values."""


@dataclass(frozen=True)
class ExportResult:
    counts: dict[str, int]
    warnings: tuple[str, ...]
    data_through: date | None = None
    stale: tuple[str, ...] = ()
    export_date: date | None = None


# business events whose latest date says how far the export's data reaches
DATA_THROUGH_COLUMNS: dict[str, tuple[str, ...]] = {
    cs.PO_LINES.name: ("d_order", "d_first_receipt", "d_received"),
    cs.PRODUCTION_ORDERS.name: ("d_order", "d_first_receipt", "d_completed"),
    cs.CUSTOMER_LINES.name: ("d_order", "d_first_shipment", "d_shipped"),
}


def data_through(tables: dict[str, pa.Table], as_of: date) -> date | None:
    """The latest order, receipt, completion or shipment date not after `as_of` (planned and
    future dates are ignored); None when the export holds none."""
    latest: date | None = None
    cut = pa.scalar(as_of, pa.date32())
    for name, columns in DATA_THROUGH_COLUMNS.items():
        table = tables.get(name)
        if table is None:
            continue
        for column in columns:
            values = table.column(column)
            top = pc.max(pc.filter(values, pc.less_equal(values, cut))).as_py()
            if top is not None and (latest is None or top > latest):
                latest = top
    return latest


def export_date_for(as_of: date, through: date | None, fresh_within_days: int) -> date:
    """`as_of` while the data is fresh; the data's last day when it ends more than
    `fresh_within_days` before `as_of` (an ERP copy that stopped), so the app never offers days
    the data does not cover."""
    if through is not None and (as_of - through).days > fresh_within_days:
        return through
    return as_of


def read_only_statements(dialect: str, trust_login: bool) -> tuple[str, ...]:
    """Statements that make the transaction read-only, per SQLAlchemy dialect name."""
    if dialect == "postgresql":
        return ("SET TRANSACTION READ ONLY",)
    if dialect == "sqlite":
        return ("PRAGMA query_only = ON",)
    if trust_login:
        return ()
    raise ExportError(
        f"dialect {dialect!r} has no read-only switch here: use a SELECT-only login and set "
        "export.source.trust_readonly_login: true"
    )


@contextmanager
def open_source(cfg: SourceConfig, password: str | None = None) -> Iterator[Fetch]:
    """Yield `fetch(sql) -> (columns, rows)` on a read-only connection; every SQL is checked.

    `password` (the Settings connection, decrypted in memory) wins over `password_env`."""
    url = make_url(cfg.url)
    if password is not None:
        url = url.set(password=password)
    elif cfg.password_env:
        password = os.environ.get(cfg.password_env)
        if password is None:
            raise ExportError(f"environment variable {cfg.password_env} is not set")
        url = url.set(password=password)
    if url.drivername.startswith("duckdb"):
        with _duckdb_source(url.database or "") as fetch:
            yield fetch
        return
    statements = read_only_statements(url.get_backend_name(), cfg.trust_readonly_login)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            for stmt in statements:
                conn.exec_driver_sql(stmt, execution_options=RAW_SQL)
            try:
                yield _sqlalchemy_fetch(conn)
            finally:
                conn.rollback()
    finally:
        engine.dispose()


Stream = Callable[[str], Iterator[tuple[list[str], Sequence[Sequence[Any]]]]]
STREAM_ROWS = 50_000


@contextmanager
def open_stream(
    cfg: SourceConfig, password: str | None = None, batch: int = STREAM_ROWS
) -> Iterator[Stream]:
    """As `open_source`, but `stream(sql)` yields `(columns, rows)` chunks of `batch` rows: the raw
    ERP tables (millions of movement lines) are never held in memory at once. The last chunk is
    always empty, so an empty table still reports its columns."""
    url = make_url(cfg.url)
    if password is not None:
        url = url.set(password=password)
    elif cfg.password_env:
        password = os.environ.get(cfg.password_env)
        if password is None:
            raise ExportError(f"environment variable {cfg.password_env} is not set")
        url = url.set(password=password)
    if url.drivername.startswith("duckdb"):
        database = url.database or ""
        if not database or database == ":memory:":
            raise ExportError("a duckdb source needs a database file (duckdb:////path/file.duckdb)")
        con = duckdb.connect(database, read_only=True)
        try:

            def duck_stream(sql: str) -> Iterator[tuple[list[str], Sequence[Sequence[Any]]]]:
                cursor = con.execute(check_select(sql))
                columns = [d[0] for d in cursor.description or ()]
                while rows := cursor.fetchmany(batch):
                    yield columns, rows
                yield columns, []

            yield duck_stream
        finally:
            con.close()
        return
    backend = url.get_backend_name()
    statements = read_only_statements(backend, cfg.trust_readonly_login)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            for stmt in statements:
                conn.exec_driver_sql(stmt, execution_options=RAW_SQL)
            options = {**RAW_SQL, "stream_results": backend == "postgresql"}

            def sql_stream(sql: str) -> Iterator[tuple[list[str], Sequence[Sequence[Any]]]]:
                result = conn.exec_driver_sql(check_select(sql), execution_options=options)
                columns = list(result.keys())
                try:
                    while rows := result.fetchmany(batch):
                        yield columns, rows
                    yield columns, []
                finally:
                    result.close()

            try:
                yield sql_stream
            finally:
                conn.rollback()
    finally:
        engine.dispose()


@contextmanager
def _duckdb_source(database: str) -> Iterator[Fetch]:
    if not database or database == ":memory:":
        raise ExportError("a duckdb source needs a database file (duckdb:////path/file.duckdb)")
    con = duckdb.connect(database, read_only=True)
    try:

        def fetch(sql: str) -> Rows:
            cursor = con.execute(check_select(sql))
            columns = [d[0] for d in cursor.description or ()]
            return columns, cursor.fetchall()

        yield fetch
    finally:
        con.close()


def _sqlalchemy_fetch(conn: Connection) -> Fetch:
    def fetch(sql: str) -> Rows:
        result = conn.exec_driver_sql(check_select(sql), execution_options=RAW_SQL)
        return list(result.keys()), result.fetchall()

    return fetch


def _to_date(value: Any) -> date | None:
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(str(value).strip()[:10])


def _to_bool(value: Any) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "t", "yes", "y"):
        return True
    if text in ("0", "false", "f", "no", "n"):
        return False
    raise ValueError("not a boolean")


_COERCE: dict[pa.DataType, Callable[[Any], Any]] = {
    cs.STR: lambda v: None if v is None else str(v),
    cs.F64: lambda v: None if v is None else float(v),
    cs.I64: lambda v: None if v is None else int(v),
    cs.I32: lambda v: None if v is None else int(v),
    cs.DATE: _to_date,
    cs.BOOL: _to_bool,
}


def to_arrow(spec: cs.TableSpec, columns: list[str], rows: Sequence[Sequence[Any]]) -> pa.Table:
    """Pick the contract columns by name and coerce each value to the contract type."""
    index = {c: i for i, c in enumerate(columns)}
    missing = [c for c, _ in spec.columns if c not in index and c not in spec.optional_columns]
    if missing:
        raise ExportError(f"{spec.name}: the query lacks columns {missing}")
    arrays = []
    for column, kind in spec.columns:
        if column not in index:  # an optional column the view does not have: all null
            arrays.append(pa.nulls(len(rows), type=kind))
            continue
        i, coerce = index[column], _COERCE[kind]
        try:
            values = [coerce(row[i]) for row in rows]
        except (TypeError, ValueError, ArithmeticError):
            raise ExportError(f"{spec.name}.{column}: values do not convert to {kind}") from None
        arrays.append(pa.array(values, type=kind))
    return pa.Table.from_arrays(arrays, schema=spec.schema)


def query_for(name: str, query: TableQuery) -> str:
    return view_query(query.view) if query.view is not None else check_select(query.sql or "")


def run_export(
    cfg: ExportConfig, data_dir: Path, as_of: date, *, events_from_store: bool = False
) -> ExportResult:
    """Export every configured table into `data_dir/contract`, then run the contract check.

    With `events_from_store` (`delay_events.source: store`) `delay_events` is neither required
    nor read, even when configured: the runner's `events` step writes it and checks the whole
    package, so the check here is left to that step."""
    later = {cs.DELAY_EVENTS.name} if events_from_store else set()
    missing = [
        t.name
        for t in cs.TABLES
        if not t.optional and t.name not in cfg.tables and t.name not in later
    ]
    if missing:
        raise ExportError(f"no view or sql configured for required tables {missing}")
    queries = {name: query_for(name, q) for name, q in cfg.tables.items() if name not in later}
    ensure_allowed(cfg.synthetic, data_dir, "nightly export (export.synthetic)")
    tables: dict[str, pa.Table] = {}
    with open_source(cfg.source) as fetch:
        for spec in cs.TABLES:
            if spec.name in queries:
                columns, rows = fetch(queries[spec.name])
                tables[spec.name] = to_arrow(spec, columns, rows)
    through = data_through(tables, as_of)
    export_date = export_date_for(as_of, through, cfg.fresh_within_days)
    counts = write_package(
        data_dir,
        tables,
        synthetic=cfg.synthetic,
        export_date=export_date,
        source="nightly-export",
        run_date=as_of,
        data_through=through,
    )
    if events_from_store:
        return ExportResult(counts, (), data_through=through, export_date=export_date)
    package = check_package(data_dir)
    return ExportResult(
        counts=counts,
        warnings=package.warnings,
        data_through=through,
        export_date=export_date,
        stale=package.stale,
    )
