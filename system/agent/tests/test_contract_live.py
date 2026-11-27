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
