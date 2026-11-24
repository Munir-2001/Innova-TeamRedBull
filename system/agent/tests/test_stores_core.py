"""Store migrations (steps/shared/stores/core.py) and the run catalog, on temp dirs only."""

import hashlib
from datetime import date
from pathlib import Path

import duckdb
import pytest

from steps.s01_email_in import mail_store
from steps.s02_delay_event import readings_store
from steps.shared.stores import catalog
from steps.shared.stores.core import (
    MigrationError,
    backup_dir,
    check_migration,
    load_migrations,
    open_read_only,
    open_store,
    store_version,
)

V1 = "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, d DATE);\n"
V2 = (
    "-- v2: a column and a view; nothing else changes\n"
    "ALTER TABLE t ADD COLUMN IF NOT EXISTS score DOUBLE;\n"
    "CREATE OR REPLACE VIEW t_named AS\n"
    "  SELECT * FROM t WHERE name IS DISTINCT FROM 'x; drop table t';\n"
    "CREATE INDEX IF NOT EXISTS t_name ON t (name);\n"
)


def _write(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (folder / name).write_text(sql, "utf-8")
    return folder


def _row_hash(con: duckdb.DuckDBPyConnection) -> str:
    rows = con.execute("SELECT id, name, d FROM t ORDER BY id").fetchall()
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def test_migrate_v1_to_v2_keeps_rows_and_records_versions(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1})
    con = open_store(store, "demo", mig)
    con.executemany("INSERT INTO t VALUES (?, ?, ?)", [(1, "a", date(2025, 1, 2)), (2, None, None)])
    before = _row_hash(con)
    assert store_version(con, "demo") == 1
    con.close()

    _write(mig, {"0002_score.sql": V2})
    con = open_store(store, "demo", mig)
    assert _row_hash(con) == before
    assert store_version(con, "demo") == 2
    versions = con.execute(
        "SELECT store, version, file FROM schema_versions ORDER BY version"
    ).fetchall()
    assert versions == [("demo", 1, "0001_init.sql"), ("demo", 2, "0002_score.sql")]
    assert con.execute("SELECT count(*) FROM t_named").fetchone() == (2,)
    con.close()

    # opening again applies nothing and makes no new backup
    n_backups = len(list(backup_dir(store).iterdir()))
    open_store(store, "demo", mig).close()
    assert len(list(backup_dir(store).iterdir())) == n_backups


def test_backup_made_before_migration(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1})
    con = open_store(store, "demo", mig)
    assert not backup_dir(store).exists()  # a new file has nothing to back up
    con.execute("INSERT INTO t VALUES (1, 'a', NULL)")
    con.close()

    _write(mig, {"0002_score.sql": V2})
    open_store(store, "demo", mig).close()
    copies = list(backup_dir(store).glob("*.duckdb"))
    assert len(copies) == 1
    assert ".v1-to-v2." in copies[0].name
    old = duckdb.connect(str(copies[0]), read_only=True)
    assert store_version(old, "demo") == 1
    assert "score" not in [r[0] for r in old.execute("DESCRIBE t").fetchall()]
    old.close()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE t;",
        "DELETE FROM t;",
        "UPDATE t SET name = 'a';",
        "INSERT INTO t VALUES (1, 'a', NULL);",
        "ALTER TABLE t DROP COLUMN name;",
        "ALTER TABLE t ADD COLUMN x INTEGER, DROP COLUMN name;",
        "ALTER TABLE t RENAME TO u;",
        "ALTER TABLE t ALTER COLUMN name TYPE INTEGER;",
        "CREATE OR REPLACE TABLE t (id INTEGER);",
        "CREATE TABLE u AS SELECT * FROM t;",
        "TRUNCATE t;",
        "ATTACH 'other.duckdb';",
        "CREATE TABLE u (id INTEGER); DROP TABLE t;",
        "",
    ],
)
def test_forbidden_statement_refused(sql: str) -> None:
    with pytest.raises(MigrationError):
        check_migration(sql)


def test_allowed_statements_pass() -> None:
    assert len(check_migration(V1 + V2)) == 4


def _tables(con: duckdb.DuckDBPyConnection) -> set[str]:
    rows = con.execute("SELECT table_name FROM information_schema.tables").fetchall()
    return {r[0] for r in rows}


# `drops` = run as it is, the text drops the table `victim`: a string or comment form hides the DROP
@pytest.mark.parametrize(
    ("sql", "drops"),
    [
        ("CREATE TABLE a (x TEXT DEFAULT '--'); DROP TABLE victim; --'", True),
        (
            "CREATE TABLE a (x TEXT DEFAULT '/*'); DROP TABLE victim;"
            " CREATE TABLE b (y TEXT DEFAULT '*/');",
            True,
        ),
        (
            "CREATE TABLE a (x TEXT DEFAULT $$ ' $$); DROP TABLE victim;"
            " CREATE TABLE b (y TEXT DEFAULT $$ ' $$);",
            True,
        ),
        (
            "CREATE TABLE a (x TEXT DEFAULT E'\\''); DROP TABLE victim;"
            " CREATE TABLE b (y TEXT DEFAULT E'\\'');",
            True,
        ),
        ("CREATE TABLE a (x INTEGER) /* /* */ ' */; DROP TABLE victim; /* ' */", True),
        ("CREATE TABLE a (x INTEGER); -- note\r DROP TABLE victim;\r\n", True),
        ("CREATE TABLE a (x INTEGER); DROP TABLE victim;", True),
        ("CREATE OR REPLACE TABLE victim (id INTEGER);", False),
        ("CREATE TABLE a (x TEXT DEFAULT $tag$v$tag$);", False),
        ("CREATE TABLE a (x TEXT DEFAULT e'v');", False),
        ("CREATE TABLE a (x INTEGER) /* outer /* inner */ outer */;", False),
        ("CREATE MACRO m(a) AS a + 1;", False),
        ("CREATE SECRET s (TYPE S3);", False),
        ("CREATE SCHEMA other;", False),
        ("CREATE SEQUENCE q;", False),
        ("CREATE TYPE mood AS ENUM ('a', 'b');", False),
        ("CREATE TABLE u AS SELECT * FROM victim;", False),
        ("ALTER TABLE victim DROP COLUMN name;", False),
        ("ALTER TABLE victim RENAME TO u;", False),
        ("COMMENT ON TABLE victim IS 'x';", False),
        ("CREATE TABLE (", False),
    ],
)
def test_migration_guard_tricks(sql: str, drops: bool) -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE victim (id INTEGER, name TEXT)")
    if drops:
        assert "DROP" in [s.type.name for s in con.extract_statements(sql)]
        con.execute(sql)
        assert "victim" not in _tables(con)
    con.close()
    with pytest.raises(MigrationError):
        check_migration(sql)


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        (
            "CREATE TABLE victim (x TEXT DEFAULT $$v$$);",
            "dollar-quoted and escape strings are not allowed in a migration",
        ),
        (
            "CREATE TABLE victim (x TEXT DEFAULT E'v');",
            "dollar-quoted and escape strings are not allowed in a migration",
        ),
        (
            "CREATE TABLE victim (x INTEGER) /* a /* b */ c */;",
            "nested block comments are not allowed in a migration",
        ),
        ("DROP TABLE victim;", "only CREATE and ALTER statements: found DROP"),
        ("CREATE TABLE victim (", "the migration does not parse (ParserException)"),
    ],
)
def test_new_refusals_hold_no_text_of_the_file(sql: str, message: str) -> None:
    with pytest.raises(MigrationError) as refused:
        check_migration(sql)
    assert str(refused.value) == message


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("CREATE TABLE a (x TEXT DEFAULT 'p;q');", ["create table a (x text default '' )"]),
        ("CREATE TABLE a (x INTEGER); -- note", ["create table a (x integer)"]),
        ("CREATE TABLE a (x TEXT DEFAULT '--');", ["create table a (x text default '' )"]),
        (
            "-- header\nCREATE TABLE a (x INTEGER);\n-- rows: insert them at night, never here\n",
            ["create table a (x integer)"],
        ),
        (
            "CREATE TABLE a (x INTEGER); /* drop nothing */ CREATE INDEX a_x ON a (x);",
            ["create table a (x integer)", "create index a_x on a (x)"],
        ),
        ("CREATE TABLE \"e\" (x TEXT DEFAULT 'e');", ["create table '' (x text default '' )"]),
    ],
)
def test_migration_guard_allows(sql: str, expected: list[str]) -> None:
    assert check_migration(sql) == expected


def test_what_is_checked_is_what_runs(tmp_path: Path) -> None:
    sql = (
        "CREATE TABLE a (x TEXT DEFAULT '--', n INTEGER);\n"
        "CREATE TABLE b (y TEXT DEFAULT ';'); -- drop nothing\n"
    )
    mig = _write(tmp_path / "mig", {"0001_init.sql": sql})
    con = open_store(tmp_path / "s.duckdb", "demo", mig)
    assert _tables(con) == {"a", "b", "schema_versions"}
    con.execute("INSERT INTO a (n) VALUES (1)")
    con.execute("INSERT INTO b DEFAULT VALUES")
    assert con.execute("SELECT x FROM a").fetchone() == ("--",)
    assert con.execute("SELECT y FROM b").fetchone() == (";",)
    con.close()


@pytest.mark.parametrize(
    "folder", [mail_store.MIGRATIONS, readings_store.MIGRATIONS, catalog.MIGRATIONS]
)
def test_existing_migrations_still_load(folder: Path) -> None:
    loaded = load_migrations(folder)
    assert loaded
    for m in loaded:
        assert m.sha256 == hashlib.sha256((folder / m.file).read_bytes()).hexdigest()


def test_forbidden_file_refused_before_store_touched(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1})
    open_store(store, "demo", mig).close()
    _write(mig, {"0002_bad.sql": "ALTER TABLE t DROP COLUMN name;"})
    with pytest.raises(MigrationError, match="0002_bad.sql"):
        open_store(store, "demo", mig)
    assert not backup_dir(store).exists()
    con = open_read_only(store)
    assert store_version(con, "demo") == 1
    con.close()


def test_failed_migration_rolls_back(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1})
    open_store(store, "demo", mig).close()
    _write(mig, {"0002_broken.sql": "CREATE TABLE u (id INTEGER); CREATE VIEW v AS SELECT nope;"})
    with pytest.raises(duckdb.Error):
        open_store(store, "demo", mig)
    con = open_read_only(store)
    assert store_version(con, "demo") == 1
    tables = {
        r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()
    }
    assert "u" not in tables
    con.close()


def test_changed_applied_file_and_gaps_refused(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1})
    open_store(store, "demo", mig).close()
    _write(mig, {"0001_init.sql": V1 + "CREATE TABLE extra (id INTEGER);"})
    with pytest.raises(MigrationError, match="changed after it was applied"):
        open_store(store, "demo", mig)

    gap = _write(tmp_path / "gap", {"0001_a.sql": V1, "0003_c.sql": V2})
    with pytest.raises(MigrationError, match="versions"):
        open_store(tmp_path / "g.duckdb", "demo", gap)
    bad_name = _write(tmp_path / "name", {"1_init.sql": V1})
    with pytest.raises(MigrationError, match="NNNN"):
        open_store(tmp_path / "n.duckdb", "demo", bad_name)


def test_store_newer_than_code_refused(tmp_path: Path) -> None:
    store = tmp_path / "s.duckdb"
    mig = _write(tmp_path / "mig", {"0001_init.sql": V1, "0002_score.sql": V2})
    open_store(store, "demo", mig).close()
    old_code = _write(tmp_path / "old", {"0001_init.sql": V1})
    with pytest.raises(MigrationError, match="newer than the code"):
        open_store(store, "demo", old_code)


def test_read_only_open_never_creates(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        open_read_only(tmp_path / "absent.duckdb")
    assert not (tmp_path / "absent.duckdb").exists()


def test_catalog_insert_only(tmp_path: Path) -> None:
    path = tmp_path / "stores" / "catalog.duckdb"
    with catalog.CatalogStore(path) as cat:
        cat.insert_step("r1", "export", status="ok", counts={"emails": 3}, seconds=1.5)
        cat.insert_inputs(
            "r1", [{"path": "data/x.parquet", "bytes": 10, "sha256": "ab", "class": "erp"}]
        )
        cat.insert_run("r1", kind="nightly", status="ok", as_of=date(2025, 3, 1), git_commit="abc")
        cat.insert_run("r2", kind="nightly", status="failed")
        with pytest.raises(ValueError, match="status"):
            cat.insert_run("r3", kind="nightly", status="running")
        with pytest.raises(duckdb.ConstraintException):
            cat.insert_run("r1", kind="nightly", status="failed")
        assert cat.ok_run_ids() == {"r1"}
        assert cat.counts() == {"runs": 2, "run_steps": 1, "run_inputs": 1, "runs_ok": 1}
    con = open_read_only(path)
    assert store_version(con, catalog.NAME) == 1
    con.close()
