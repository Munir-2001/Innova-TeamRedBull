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
The check strips comments and literals as `s01_email_in/sqlguard.py` does.

`open_store` reads the store's version from `schema_versions(store, version, applied_at, file,
sha256)`, copies the file to `<dir>/backups/pre-migration/` when a migration is pending, then
applies each pending file in its own transaction. An applied file whose checksum changed, or a
store newer than the code, is refused.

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

from steps.s01_email_in.sqlguard import _COMMENTS, _LITERALS  # one stripping rule for both guards

MIGRATION_FILE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
SCHEMA_VERSIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_versions (
  store TEXT NOT NULL, version INTEGER NOT NULL, applied_at TIMESTAMP NOT NULL,
  file TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY (store, version))
"""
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


def check_migration(sql: str) -> list[str]:
    """The normalised statements of one migration file, or MigrationError if any is not additive."""
    bare = _LITERALS.sub(" '' ", _COMMENTS.sub(" ", sql))
    statements = [" ".join(s.lower().split()) for s in bare.split(";")]
    statements = [s for s in statements if s]
    if not statements:
        raise MigrationError("empty migration")
    for stmt in statements:
        if not any(p.match(stmt) for p in ALLOWED):
            raise MigrationError(f"only CREATE TABLE/VIEW/INDEX and ADD COLUMN: {stmt[:60]!r}")
        bad = sorted(set(re.findall(r"[a-z_]+", stmt)) & FORBIDDEN)
        if bad:
            raise MigrationError(f"keywords not allowed in a migration: {bad}")
    return statements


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
                con.execute(m.sql)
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
