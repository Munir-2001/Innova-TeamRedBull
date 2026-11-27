"""Live-export robustness of the contract check (docs/reference/live-readiness.md, 27 Nov 2026).

Each case is a defect a nightly ERP / Cyberplan view can plausibly deliver that the engine used to
take silently (wrong output) or crash on deep inside a run. The check must name the table, the
column and the count, never a value."""

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package

Change = Callable[[pa.Table], pa.Table]


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract-live")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


def _rewrite(data: Path, table: str, change: Change) -> None:
    path = data / cs.CONTRACT_DIR / cs.BY_NAME[table].file
    pq.write_table(change(pq.read_table(path)), path)


def _first(column: str, value: object, kind: pa.DataType | None = None) -> Change:
    """Set the first row's `column` to `value` (the column keeps its type unless `kind`)."""

    def change(t: pa.Table) -> pa.Table:
        i = t.schema.get_field_index(column)
        values = [value, *t.column(column).to_pylist()[1:]]
        return t.set_column(i, column, pa.array(values, kind or t.schema.field(i).type))

    return change


def _problems(copy: Path) -> tuple[str, ...]:
    with pytest.raises(ContractError) as err:
        check_package(copy)
    return err.value.problems


@pytest.mark.parametrize(
    ("table", "column"),
    [
        # a negative quantity made the engine produce a negative short qty (an invariant crash
        # after the run) or quietly less supply / demand
        ("po_lines", "qty"),
        ("production_orders", "qty"),
        ("production_components", "qty_required"),
        ("customer_lines", "qty"),
        ("delay_events", "qty_used"),
    ],
)
def test_negative_quantities_are_reported(copy: Path, table: str, column: str) -> None:
    _rewrite(copy, table, _first(column, -5.0))
    assert f"{table}.{column}: 1 negative values" in _problems(copy)


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        # 9999-12-31 crashed the run (date overflow in margin / accept_until / the links SQL)
        ("delay_events", "new_date", "9999-12-31"),
        ("po_lines", "d_original", "9999-12-31"),
        ("production_orders", "d_original", "9999-12-31"),
        ("customer_lines", "d_requested", "2999-12-31"),
        ("po_lines", "d_order", "1899-12-30"),  # the other common "no date" (Excel / SQL Server)
    ],
)
def test_placeholder_dates_are_reported(copy: Path, table: str, column: str, value: str) -> None:
    _rewrite(copy, table, _first(column, date.fromisoformat(value)))
    expected = f"{table}.{column}: 1 dates outside {cs.DATE_MIN} .. {cs.DATE_MAX}"
    assert any(p.startswith(expected) for p in _problems(copy))


def test_dates_inside_the_range_pass(package_dir: Path) -> None:
    check_package(package_dir)


def _dmy(column: str) -> Change:
    """Every value of a text date as dd/mm/yyyy (an Italian locale on the view)."""

    def change(t: pa.Table) -> pa.Table:
        i = t.schema.get_field_index(column)
        values = [f"{v[8:10]}/{v[5:7]}/{v[0:4]}" if v else v for v in t.column(column).to_pylist()]
        return t.set_column(i, column, pa.array(values, pa.string()))

    return change


@pytest.mark.parametrize(
    ("table", "column", "change", "what"),
    [
        # a pegging export date that does not parse made every MRP link disappear silently
        ("mrp_pegging", "EXPDATE", _dmy("EXPDATE"), "a date"),
        ("mrp_moves", "DUEDATE", _dmy("DUEDATE"), "a date"),
        # a BOM validity that does not parse dropped all BOM demand silently
        ("bom_line", "md_dtinval", _dmy("md_dtinval"), "a date"),
        ("bom_line", "md_dtfival", _first("md_dtfival", "sempre"), "a date"),
        # a decimal comma changed BOM quantities silently
        ("bom_line", "md_quant", _first("md_quant", "1,5"), "a number"),
        ("mrp_pegging", "QTY", _first("QTY", "12,0"), "a number"),
    ],
)
def test_text_dates_and_numbers_must_parse(
    copy: Path, table: str, column: str, change: Change, what: str
) -> None:
    _rewrite(copy, table, change)
    assert any(
        p.startswith(f"{table}.{column}: ") and p.endswith(f"values do not parse as {what}")
        for p in _problems(copy)
    )


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("mrp_pegging", "EXPDATE", "2025-12-30 00:00:00.000"),  # the real export's format
        ("mrp_pegging", "STDATE", None),  # null stays allowed where the column is not required
        ("bom_line", "md_dtfival", "2999-12-31 00:00:00.000"),  # the BOM's open end is valid
        ("bom_line", "md_quant", "-1.5"),  # negative BOM quantities exist in the real BOM
    ],
)
def test_text_values_that_parse_pass(
    copy: Path, table: str, column: str, value: str | None
) -> None:
    _rewrite(copy, table, _first(column, value))
    check_package(copy)


@pytest.mark.parametrize(
    ("d_original", "d_requested", "problem"),
    [
        (None, None, True),  # no due date: the line used to leave the BOM demand silently
        (None, date(2025, 6, 1), False),  # requested only: the due date falls back to it
        (date(2025, 6, 1), None, False),
    ],
)
def test_customer_line_needs_a_due_date(
    copy: Path, d_original: date | None, d_requested: date | None, problem: bool
) -> None:
    def change(t: pa.Table) -> pa.Table:
        return _first("d_requested", d_requested)(_first("d_original", d_original)(t))

    _rewrite(copy, "customer_lines", change)
    message = "customer_lines: 1 rows with none of (d_original, d_requested)"
    if problem:
        assert message in _problems(copy)
    else:
        check_package(copy)
