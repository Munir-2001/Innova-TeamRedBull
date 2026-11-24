# Shared (steps 1, 2, 3, 8): opens one of our DuckDB stores and brings its schema up to date.
# Input -> output: a store file + a folder of numbered SQL files -> an open connection, the
#   applied versions in `schema_versions`, a copy of the file in backups/pre-migration/.
# Called by: shared/stores/catalog.py, s01_email_in/mail_store.py,
#   s02_delay_event/readings_store.py, innova_agent/originals_cli.py.
"""Store files and their schema versions (audit 5, rule 6).

A store's schema lives in numbered files `NNNN_<name>.sql` (0001, 0002, …, no gaps). Each file
may hold only additive statements: CREATE TABLE, CREATE [OR REPLACE] VIEW, CREATE [UNIQUE]
INDEX and ALTER TABLE … ADD [COLUMN]; anything that could lose or change data (DROP, DELETE,
UPDATE, INSERT, ALTER … DROP / RENAME / ALTER COLUMN, …) is refused before the store is touched.

The check has two layers. DuckDB itself splits the file into statements and types them (only
CREATE and ALTER pass), so the guard cannot read the file differently from the database. Then
the statement shapes below are matched on each statement's text, with comments and strings
taken out in one pass; the type alone would let CREATE MACRO or ALTER … DROP COLUMN through.
Dollar-quoted strings, escape strings and nested comments are refused: our migrations need
none, and they are where a hand-written pass and DuckDB could disagree.

`open_store` reads the store's version from `schema_versions(store, version, applied_at, file,
sha256)`, copies the file to `<dir>/backups/pre-migration/` when a migration is pending, then
applies each pending file in its own transaction, statement by statement as DuckDB split and
the guard checked them. An applied file whose checksum changed, or a store newer than the code,
is refused.

One writer: DuckDB lets a single process open a file read-write, and the batch jobs run one at
a time under the nightly lock, so a store has one writer. Every other reader uses
`open_read_only`.
"""

import hashlib
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

MIGRATION_FILE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
SCHEMA_VERSIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_versions (
  store TEXT NOT NULL, version INTEGER NOT NULL, applied_at TIMESTAMP NOT NULL,
  file TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY (store, version))
"""
# What DuckDB reads as a string, a quoted name or a comment, in one pass (leftmost wins), so a
# quote inside a comment or a `--` inside a string cannot hide what follows it.
_TOKENS = re.compile(
    r"(?P<escape>(?<![A-Za-z_])[eE]')|(?P<dollar>\$\w*\$)"
    r"|(?P<quoted>'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\")"
    r"|(?P<comment>--[^\n\r]*|/\*.*?\*/)",
    re.S,
)
ADDITIVE_TYPES = (duckdb.StatementType.CREATE, duckdb.StatementType.ALTER)
# Statement shapes on the normalised text (lower case, single spaces, literals stripped).
_NAME = r"[a-z_][a-z0-9_$.]*|''"
ALLOWED = (
    re.compile(rf"^create table (if not exists )?({_NAME}) ?\("),
    re.compile(rf"^create (or replace )?view (if not exists )?({_NAME}) as "),
    re.compile(rf"^create (unique )?index (if not exists )?({_NAME}) on ({_NAME}) ?\("),
    re.compile(rf"^alter table (if exists )?({_NAME}) add (column )?(if not exists )?({_NAME}) "),
)
FORBIDDEN = frozenset(
    [
        "drop",
        "delete",
        "update",
        "insert",
        "truncate",
        "merge",
        "upsert",
        "rename",
        "attach",
        "detach",
        "copy",
        "export",
        "import",
        "install",
        "load",
        "pragma",
        "grant",
        "revoke",
        "vacuum",
        "checkpoint",
        "call",
        "execute",
        "begin",
        "commit",
        "rollback",
        "into",
    ]
)


class MigrationError(RuntimeError):
    """A migration file is refused, or the store does not match the migration files."""


@dataclass(frozen=True)
class Migration:
    version: int
    file: str
    sql: str
    sha256: str


def _bare(match: re.Match[str]) -> str:
    """What a string, quoted name or comment becomes in the checked text; refuses the rest."""
    if match.lastgroup in ("escape", "dollar"):
        raise MigrationError("dollar-quoted and escape strings are not allowed in a migration")
    if match.lastgroup == "quoted":
        return " '' "
    if match.group().startswith("/*") and "/*" in match.group()[2:]:
        raise MigrationError("nested block comments are not allowed in a migration")
    return " "


def _checked(sql: str) -> list[tuple[str, str]]:
    """Per statement of one migration file, as DuckDB splits it: the normalised text that was
    checked and the text to run. MigrationError if any statement is not additive."""
    try:
        with duckdb.connect(":memory:") as parser:
            parsed = [(s.type, s.query) for s in parser.extract_statements(sql)]
    except duckdb.Error as exc:
        # DuckDB's message quotes the file, so only the error class is kept
        raise MigrationError(f"the migration does not parse ({type(exc).__name__})") from None
    if not parsed:
        raise MigrationError("empty migration")
    out: list[tuple[str, str]] = []
    for kind, query in parsed:
        if kind not in ADDITIVE_TYPES:
            raise MigrationError(f"only CREATE and ALTER statements: found {kind.name}")
        stmt = " ".join(_TOKENS.sub(_bare, query).lower().split()).rstrip("; ")
        if ";" in stmt:
            raise MigrationError("a statement that DuckDB reads as one holds a ';'")
        if not any(p.match(stmt) for p in ALLOWED):
            raise MigrationError(f"only CREATE TABLE/VIEW/INDEX and ADD COLUMN: {stmt[:60]!r}")
        bad = sorted(set(re.findall(r"[a-z_]+", stmt)) & FORBIDDEN)
        if bad:
            raise MigrationError(f"keywords not allowed in a migration: {bad}")
        out.append((stmt, query))
    return out


def check_migration(sql: str) -> list[str]:
    """The normalised statements of one migration file, or MigrationError if any is not additive."""
    return [stmt for stmt, _ in _checked(sql)]


def load_migrations(migrations_dir: Path) -> list[Migration]:
    """All `NNNN_*.sql` files in order, checked; versions must run 1, 2, 3, … without gaps."""
    out: list[Migration] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        match = MIGRATION_FILE.match(path.name)
        if not match:
            raise MigrationError(f"migration file name must be NNNN_name.sql: {path.name}")
        text = path.read_text("utf-8")
        try:
            check_migration(text)
        except MigrationError as exc:
            raise MigrationError(f"{path.name}: {exc}") from None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        out.append(Migration(int(match.group(1)), path.name, text, digest))
    expected = list(range(1, len(out) + 1))
    if [m.version for m in out] != expected:
        raise MigrationError(f"migration versions must be {expected}: {[m.file for m in out]}")
    return out


def store_version(con: duckdb.DuckDBPyConnection, name: str) -> int:
    """The highest applied version of store `name` (0 = no `schema_versions` yet)."""
    if not _has_versions(con):
        return 0
    row = con.execute(
        "SELECT coalesce(max(version), 0) FROM schema_versions WHERE store = ?", [name]
    ).fetchone()
    return int(row[0]) if row else 0


def _has_versions(con: duckdb.DuckDBPyConnection) -> bool:
    row = con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'schema_versions'"
    ).fetchone()
    return bool(row and row[0])


def _check_applied(con: duckdb.DuckDBPyConnection, name: str, migrations: list[Migration]) -> int:
    """The current version, after checking that the applied files are the ones on disk."""
    if not _has_versions(con):
        return 0
    applied = con.execute(
        "SELECT version, sha256 FROM schema_versions WHERE store = ? ORDER BY version", [name]
    ).fetchall()
    known = {m.version: m for m in migrations}
    for version, digest in applied:
        if version not in known:
            raise MigrationError(
                f"store {name!r} is at version {version}, newer than the code "
                f"({len(migrations)} migration files)"
            )
        if known[version].sha256 != digest:
            raise MigrationError(f"{known[version].file} changed after it was applied")
    return int(applied[-1][0]) if applied else 0


def backup_dir(path: Path) -> Path:
    return path.parent / "backups" / "pre-migration"


def _backup(path: Path, name: str, current: int, target: int) -> Path:
    """Byte copy of the store (and its WAL, if any) before a migration."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    dest = backup_dir(path) / f"{path.stem}.{name}.v{current}-to-v{target}.{stamp}{path.suffix}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    wal = path.with_name(path.name + ".wal")
    if wal.exists():
        shutil.copy2(wal, dest.with_name(dest.name + ".wal"))
    return dest


def open_store(path: Path, name: str, migrations_dir: Path) -> duckdb.DuckDBPyConnection:
    """Open store `name` at `path` read-write, applying the pending migrations of
    `migrations_dir` (a backup copy is made first when the file already exists)."""
    migrations = load_migrations(migrations_dir)
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    try:
        current = _check_applied(con, name, migrations)
        pending = [m for m in migrations if m.version > current]
        if pending and existed:
            con.close()  # closing checkpoints the WAL, so the copy is the whole store
            _backup(path, name, current, migrations[-1].version)
            con = duckdb.connect(str(path))
        if pending:
            con.execute(SCHEMA_VERSIONS_DDL)
        for m in pending:
            con.begin()
            try:
                for _, query in _checked(m.sql):
                    con.execute(query)
                con.execute(
                    "INSERT INTO schema_versions VALUES (?, ?, ?, ?, ?)",
                    [name, m.version, datetime.now(UTC).replace(tzinfo=None), m.file, m.sha256],
                )
            except BaseException:
                con.rollback()
                raise
            con.commit()
    except BaseException:
        con.close()
        raise
    return con


def open_read_only(path: Path) -> duckdb.DuckDBPyConnection:
    """A reader's connection: never creates, migrates or writes the store."""
    if not path.is_file():
        raise FileNotFoundError(f"store not found: {path}")
    return duckdb.connect(str(path), read_only=True)


def table_counts(con: duckdb.DuckDBPyConnection, tables: list[str]) -> dict[str, int]:
    out = {}
    for table in tables:
        row = con.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608 - our names
        out[table] = int(row[0]) if row else 0
    return out
