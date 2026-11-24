"""Nightly step 1: contract export from read-only views (synthetic ERP-like DuckDB source)."""

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.s01_email_in import export as export_module
from steps.s01_email_in import sqlguard
from steps.s01_email_in.export import (
    ExportError,
    data_through,
    export_date_for,
    open_source,
    read_only_statements,
    run_export,
    to_arrow,
)
from steps.s01_email_in.package import copy_package, read_manifest
from steps.s01_email_in.sqlguard import UnsafeSqlError, check_select, view_query
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package
from steps.shared.nightly.config import ExportConfig, SourceConfig
from tests.nightly_helpers import build_erp_source, export_section, view_name

EXPORT_DAY = date(2025, 12, 31)


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def source(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_erp_source(original, tmp_path_factory.mktemp("erp") / "erp.duckdb")


def _sorted_rows(path: Path, key: tuple[str, ...]) -> list[dict[str, Any]]:
    rows = pq.read_table(path).to_pylist()
    return sorted(rows, key=lambda r: tuple(str(r[k]) for k in key))


def test_export_equals_the_original_package(original: Path, source: Path, tmp_path: Path) -> None:
    cfg = ExportConfig.model_validate(export_section(source))

    result = run_export(cfg, tmp_path, EXPORT_DAY)

    assert result.counts == check_package(original).row_counts
    for spec in cs.TABLES:
        ours = pq.read_table(tmp_path / "contract" / spec.file)
        assert ours.schema.equals(spec.schema), spec.name
        a = _sorted_rows(original / "contract" / spec.file, spec.key)
        b = _sorted_rows(tmp_path / "contract" / spec.file, spec.key)
        assert a == b, spec.name
    manifest = read_manifest(tmp_path)
    assert manifest["synthetic"] is True and manifest["export_date"] == "2025-12-31"
    assert manifest["source"] == "nightly-export" and manifest["run_date"] == "2025-12-31"
    assert manifest["data_through"] == result.data_through.isoformat()  # type: ignore[union-attr]
    assert (EXPORT_DAY - result.data_through).days <= 7  # type: ignore[operator]


def test_optional_tables_may_be_left_out(source: Path, tmp_path: Path) -> None:
    cfg = ExportConfig.model_validate(
        export_section(source, skip=("risk_scores", "stock_projection"))
    )

    result = run_export(cfg, tmp_path, EXPORT_DAY)

    assert "risk_scores" not in result.counts
    assert not (tmp_path / "contract" / cs.RISK_SCORES.file).exists()


def test_a_required_table_without_query_is_refused(source: Path, tmp_path: Path) -> None:
    cfg = ExportConfig.model_validate(export_section(source, skip=("po_lines",)))

    with pytest.raises(ExportError, match="po_lines"):
        run_export(cfg, tmp_path, EXPORT_DAY)


def test_delay_events_from_the_store_need_no_view(source: Path, tmp_path: Path) -> None:
    section = export_section(source, skip=("delay_events",))
    with pytest.raises(ExportError, match="delay_events"):
        run_export(ExportConfig.model_validate(section), tmp_path / "a", EXPORT_DAY)
    section["tables"]["delay_events"] = {"view": "V_NOT_THERE"}  # configured, never queried

    result = run_export(
        ExportConfig.model_validate(section), tmp_path / "b", EXPORT_DAY, events_from_store=True
    )

    assert "delay_events" not in result.counts and result.warnings == ()
    assert not (tmp_path / "b" / "contract" / cs.DELAY_EVENTS.file).exists()


def test_a_query_without_a_contract_column_is_refused(source: Path, tmp_path: Path) -> None:
    section = export_section(source)
    section["tables"]["bom_header"] = {"sql": f"SELECT db_coddb FROM {view_name('bom_header')}"}

    with pytest.raises(ExportError, match="bom_header: the query lacks columns"):
        run_export(ExportConfig.model_validate(section), tmp_path, EXPORT_DAY)


def test_a_broken_package_fails_the_contract_check(source: Path, tmp_path: Path) -> None:
    section = export_section(source)
    section["tables"]["bom_header"] = {
        "sql": f"SELECT db_coddb, 'Z' AS db_fantasma, db_verscorr FROM {view_name('bom_header')}"
    }

    with pytest.raises(ContractError, match="db_fantasma"):
        run_export(ExportConfig.model_validate(section), tmp_path, EXPORT_DAY)


def test_unknown_contract_tables_are_refused_in_the_config(source: Path) -> None:
    section = export_section(source)
    section["tables"]["po_lines_typo"] = {"view": "X"}

    with pytest.raises(ValueError, match="unknown contract tables"):
        ExportConfig.model_validate(section)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select * from v_po;",
        "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
        "  -- comment\nSELECT replace(code, ',', '.') FROM v /* note */",
        "SELECT 'insert; drop' AS text_with_keywords",
        'SELECT "update" FROM v',
    ],
)
def test_single_select_statements_pass(sql: str) -> None:
    assert check_select(sql).lower().lstrip().startswith(("select", "with", "--"))
    assert not check_select(sql).endswith(";")


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("", "empty"),
        ("-- only a comment", "empty"),
        ("SELECT 1; SELECT 2", "more than one statement"),
        ("DELETE FROM v", "must start with SELECT or WITH"),
        ("PRAGMA query_only = OFF", "must start with SELECT or WITH"),
        ("WITH d AS (DELETE FROM v RETURNING *) SELECT * FROM d", "delete"),
        ("SELECT * INTO new_table FROM v", "into"),
        ("SELECT 1; ATTACH 'x.db'", "more than one statement"),
        ("select * from v for update", "update"),
    ],
)
def test_anything_else_is_refused(sql: str, reason: str) -> None:
    with pytest.raises(UnsafeSqlError, match=reason):
        check_select(sql)


@pytest.mark.parametrize(
    ("sql", "runs"),
    [
        ("SELECT * FROM v WHERE c = 'a--b'", "SELECT * FROM v WHERE c = 'a--b'"),
        (
            "SELECT * FROM v WHERE c = 'a/*b' AND d = 'c*/d'",
            "SELECT * FROM v WHERE c = 'a/*b' AND d = 'c*/d'",
        ),
        ("SELECT 1 -- it's a note\n", "SELECT 1"),
        ("SELECT 1 /* don't; drop */ + 2;", "SELECT 1   + 2"),
        ("SELECT 'a' -- one\r, 'b'", "SELECT 'a'  \r, 'b'"),
        (
            "SELECT col$name, [Load Date], DATE'2025-01-02' FROM v",
            "SELECT col$name, [Load Date], DATE'2025-01-02' FROM v",
        ),
        ("SELECT 'US$ 5 $', 'e' FROM v", "SELECT 'US$ 5 $', 'e' FROM v"),
    ],
)
def test_what_runs_is_the_query_without_its_comments(sql: str, runs: str) -> None:
    assert check_select(sql) == runs


# `drops` = run as it is on a writable DuckDB, the text drops the table `victim`
@pytest.mark.parametrize(
    ("sql", "message", "drops"),
    [
        (
            "SELECT $$ ' $$ ; DROP TABLE victim; SELECT $$ ' $$",
            "dollar-quoted and escape strings are not allowed",
            True,
        ),
        (
            "SELECT E'\\'' ; DROP TABLE victim; SELECT E'\\''",
            "dollar-quoted and escape strings are not allowed",
            True,
        ),
        (
            "SELECT [1, 2][length(']')]; DROP TABLE victim; SELECT ' '' '",
            "a quote inside a [bracketed] name is not allowed",
            True,
        ),
        ("SELECT $tag1$x$tag1$", "dollar-quoted and escape strings are not allowed", False),
        ("SELECT e'x' FROM victim", "dollar-quoted and escape strings are not allowed", False),
        ("SELECT a$b$c FROM victim", "dollar-quoted and escape strings are not allowed", False),
    ],
)
def test_strings_the_guard_cannot_read_are_refused(sql: str, message: str, drops: bool) -> None:
    if drops:
        con = duckdb.connect(":memory:")
        con.execute("CREATE TABLE victim (id INTEGER)")
        con.execute(sql)
        tables = con.execute("SELECT table_name FROM information_schema.tables").fetchall()
        con.close()
        assert tables == []
    with pytest.raises(UnsafeSqlError) as refused:
        check_select(sql)
    assert str(refused.value) == message


@pytest.mark.parametrize("view", ["po; DROP TABLE x", "a b", "x.y.z.w", "1view"])
def test_view_names_must_be_plain(view: str) -> None:
    with pytest.raises(UnsafeSqlError):
        view_query(view)


def test_view_query_accepts_schema_qualified_names() -> None:
    assert view_query("erp.V_PO_LINES") == "SELECT * FROM erp.V_PO_LINES"


def _no_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export_module, "check_select", lambda sql: sql)


def test_duckdb_source_is_opened_read_only(source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_guard(monkeypatch)  # even past the SQL guard, the connection refuses writes
    before = source.stat().st_mtime_ns

    with open_source(SourceConfig(url=f"duckdb:///{source}")) as fetch:
        columns, rows = fetch(f"SELECT count(*) AS n FROM {view_name('po_lines')}")
        assert columns == ["n"] and rows[0][0] > 0
        with pytest.raises(duckdb.Error):
            fetch("CREATE TABLE intruder AS SELECT 1")

    assert source.stat().st_mtime_ns == before


def test_duckdb_source_needs_a_file() -> None:
    with (
        pytest.raises(ExportError, match="database file"),
        open_source(SourceConfig(url="duckdb:///:memory:")),
    ):
        pass


def test_sqlite_source_is_query_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "erp.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE v (a TEXT)")
        con.execute("INSERT INTO v VALUES ('x')")
    _no_guard(monkeypatch)

    with open_source(SourceConfig(url=f"sqlite:///{db}")) as fetch:
        assert fetch("SELECT a FROM v") == (["a"], [("x",)])
        with pytest.raises(Exception, match="readonly|read-only|query_only"):
            fetch("INSERT INTO v VALUES ('y')")

    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM v").fetchone() == (1,)


def test_percent_signs_reach_the_driver_unchanged(tmp_path: Path) -> None:
    db = tmp_path / "erp.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE v (a TEXT)")
        con.executemany("INSERT INTO v VALUES (?)", [("x%y",), ("xy",)])

    with open_source(SourceConfig(url=f"sqlite:///{db}")) as fetch:
        assert fetch("SELECT a FROM v WHERE a LIKE '%!%%' ESCAPE '!'") == (["a"], [("x%y",)])


def test_the_guard_runs_on_every_source_query(tmp_path: Path) -> None:
    db = tmp_path / "erp.sqlite"
    sqlite3.connect(db).close()

    with open_source(SourceConfig(url=f"sqlite:///{db}")) as fetch, pytest.raises(UnsafeSqlError):
        fetch("DROP TABLE v")


@pytest.mark.parametrize(
    ("dialect", "trust", "expected"),
    [
        ("postgresql", False, ("SET TRANSACTION READ ONLY",)),
        ("sqlite", False, ("PRAGMA query_only = ON",)),
        ("mssql", True, ()),
    ],
)
def test_read_only_statements_per_dialect(
    dialect: str, trust: bool, expected: tuple[str, ...]
) -> None:
    assert read_only_statements(dialect, trust) == expected


def test_dialects_without_a_read_only_switch_need_a_trusted_login() -> None:
    with pytest.raises(ExportError, match="trust_readonly_login"):
        read_only_statements("mssql", False)
    with (
        pytest.raises(ExportError, match="trust_readonly_login"),
        open_source(SourceConfig(url="mssql+pyodbc://u@h/db")),
    ):
        pass


def test_password_comes_from_the_environment(source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = SourceConfig(url=f"duckdb:///{source}", password_env="NIGHTLY_TEST_PW")
    monkeypatch.delenv("NIGHTLY_TEST_PW", raising=False)
    with pytest.raises(ExportError, match="NIGHTLY_TEST_PW is not set"), open_source(cfg):
        pass
    monkeypatch.setenv("NIGHTLY_TEST_PW", "secret")
    with open_source(cfg) as fetch:
        assert fetch("SELECT 1 AS one") == (["one"], [(1,)])


def test_values_are_coerced_to_the_contract_types() -> None:
    columns = [c for c, _ in cs.SUPPLIER_ITEM_LEADTIMES.columns]
    row = [123, "C1", Decimal("4"), Decimal("1.5"), 2.0, "3.25", 1, 0.5]

    table = to_arrow(cs.SUPPLIER_ITEM_LEADTIMES, columns, [row])

    assert table.to_pylist()[0] == {
        "supplier": "123", "item": "C1", "received_lines": 4, "median_lt_planned": 1.5,
        "median_lt_actual": 2.0, "p80_lt_actual": 3.25, "lt_gap_days": 1.0, "pct_late": 0.5,
    }  # fmt: skip


def test_dates_and_booleans_are_coerced() -> None:
    spec = cs.RISK_SCORES
    columns = [c for c, _ in spec.columns]
    stamp = datetime(2025, 6, 16, 8, tzinfo=UTC)
    rows = [
        [stamp, "2025", "", "1", "1", 0.5, None, None, "tuned_train_only", "v"],
        ["2025-06-23T00:00:00", "2025", "", "1", "1", 0.5, None, None, "tuned_train_only", "v"],
    ]
    table = to_arrow(spec, columns, rows)
    assert table.column("as_of").to_pylist() == [date(2025, 6, 16), date(2025, 6, 23)]
    po = to_arrow(
        cs.PRODUCTION_ORDERS,
        [c for c, _ in cs.PRODUCTION_ORDERS.columns],
        [[None] * 6 + ["yes"] + [None] * 16, [None] * 6 + ["0"] + [None] * 16],
    )
    assert po.column("subcontracted").to_pylist() == [True, False]


def test_values_that_do_not_convert_are_reported_by_column_only() -> None:
    columns = [c for c, _ in cs.PRODUCTION_ORDERS.columns]
    with pytest.raises(ExportError, match=r"production_orders.subcontracted") as info:
        to_arrow(cs.PRODUCTION_ORDERS, columns, [[None] * 6 + ["maybe-secret"] + [None] * 16])
    assert "maybe-secret" not in str(info.value)


def test_copy_package_refuses_an_existing_target(original: Path, tmp_path: Path) -> None:
    copy_package(original, tmp_path)
    with pytest.raises(FileExistsError):
        copy_package(original, tmp_path)


def test_a_manifest_that_is_not_an_object_is_refused(tmp_path: Path) -> None:
    (tmp_path / "contract").mkdir()
    (tmp_path / "contract" / cs.MANIFEST).write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError, match="not a JSON object"):
        read_manifest(tmp_path)


def test_guard_module_lists_write_keywords() -> None:
    assert {"insert", "update", "delete", "attach", "copy", "into"} <= sqlguard.FORBIDDEN


def _dates(**columns: list[date | None]) -> pa.Table:
    return pa.table({k: pa.array(v, type=pa.date32()) for k, v in columns.items()})


def _tables(po: list[date | None], shipped: list[date | None]) -> dict[str, pa.Table]:
    none = [None] * len(po)
    return {
        "po_lines": _dates(d_order=po, d_first_receipt=none, d_received=none),
        "customer_lines": _dates(
            d_order=[None] * len(shipped), d_first_shipment=shipped, d_shipped=shipped
        ),
    }


RUN = date(2026, 11, 17)


@pytest.mark.parametrize(
    ("po", "shipped", "through", "export_date"),
    [
        # the source stopped at the end of 2025: run in Nov 2026, the data's last day
        ([date(2025, 12, 31), date(2025, 6, 1)], [date(2025, 12, 30)], date(2025, 12, 31),
         date(2025, 12, 31)),
        # a fresh source (a weekend gap): as_of
        ([date(2026, 11, 14)], [None], date(2026, 11, 14), RUN),
        ([date(2026, 11, 10)], [], date(2026, 11, 10), RUN),  # exactly 7 days behind: fresh
        ([date(2026, 11, 9)], [], date(2026, 11, 9), date(2026, 11, 9)),  # 8 days: stale
        # future (planned) dates are ignored
        ([date(2027, 1, 1), date(2025, 12, 31)], [date(2026, 12, 1)], date(2025, 12, 31),
         date(2025, 12, 31)),
        ([None], [None], None, RUN),  # no business date at all: as_of
    ],
)  # fmt: skip
def test_export_date_follows_the_data(
    po: list[date | None],
    shipped: list[date | None],
    through: date | None,
    export_date: date,
) -> None:
    found = data_through(_tables(po, shipped), RUN)
    assert found == through
    assert export_date_for(RUN, found, 7) == export_date


def test_the_freshness_window_is_configurable() -> None:
    assert export_date_for(RUN, date(2026, 11, 16), 0) == date(2026, 11, 16)
    assert export_date_for(RUN, RUN, 0) == RUN
