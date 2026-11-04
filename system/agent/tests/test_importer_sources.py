"""Raw DATA_DIR files are mapped to the canonical column names the app reads."""

from pathlib import Path

import duckdb
import pytest

from innova_agent.importer.sources import SourceShapeError, canonical_emails_sql


def _write(path: Path, select: str) -> str:
    duckdb.sql(f"COPY ({select}) TO '{path}' (FORMAT parquet)")
    return f"read_parquet('{path}')"


def _columns(con: duckdb.DuckDBPyConnection, source: str) -> set[str]:
    return {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()}


def test_raw_mailbox_parse_is_mapped(tmp_path: Path) -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone = 'Europe/Rome'")
    source = _write(
        tmp_path / "raw.parquet",
        "SELECT 7::INTEGER AS i, 'm1' AS message_id, 't1' AS thread_id, "
        "'2025-06-02T09:15:00+02:00' AS date, 'x' AS from_, 'y' AS \"to\", "
        "'s' AS subject, 'b' AS body",
    )
    sql = canonical_emails_sql(source, _columns(con, source))
    row = con.execute(
        f"SELECT email_id, strftime(sent_at, '%Y-%m-%d %H:%M'), sender, recipients, message_id "
        f"FROM ({sql})"
    ).fetchone()
    assert row == (7, "2025-06-02 09:15", "x", "y", "m1")
    assert {"i", "date", "from_", "to"}.isdisjoint(
        {r[0] for r in con.execute(f"DESCRIBE {sql}").fetchall()}
    )


def test_unparseable_dates_become_null(tmp_path: Path) -> None:
    con = duckdb.connect()
    source = _write(
        tmp_path / "raw.parquet",
        "SELECT 1::INTEGER AS i, 'not a date' AS date, 'x' AS from_, 'y' AS \"to\"",
    )
    sql = canonical_emails_sql(source, _columns(con, source))
    assert con.execute(f"SELECT sent_at FROM ({sql})").fetchone() == (None,)


def test_canonical_files_pass_through(tmp_path: Path) -> None:
    con = duckdb.connect()
    source = _write(
        tmp_path / "clean.parquet",
        "SELECT 3::INTEGER AS email_id, TIMESTAMPTZ '2025-06-02 07:15:00+00' AS sent_at, "
        "'x' AS sender, 'y' AS recipients",
    )
    sql = canonical_emails_sql(source, _columns(con, source))
    assert con.execute(f"SELECT email_id, sender FROM ({sql})").fetchone() == (3, "x")


def test_unknown_shape_is_refused(tmp_path: Path) -> None:
    con = duckdb.connect()
    source = _write(tmp_path / "odd.parquet", "SELECT 1 AS id")
    with pytest.raises(SourceShapeError, match="emails.parquet"):
        canonical_emails_sql(source, _columns(con, source))
