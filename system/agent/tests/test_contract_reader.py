"""Contract package check: a valid package passes; each kind of defect is reported."""

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.cli import main
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from innova_agent.fixtures.writer import RealDataGuardError
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package, open_contract
from steps.shared.data.contract_data import ContractData


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


def _root(data: Path) -> Path:
    return data / cs.CONTRACT_DIR


def _rewrite(data: Path, table: str, change: Callable[[pa.Table], pa.Table]) -> None:
    path = _root(data) / cs.BY_NAME[table].file
    pq.write_table(change(pq.read_table(path)), path)


def _manifest(data: Path, **changes: object) -> None:
    path = _root(data) / cs.MANIFEST
    manifest = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**manifest, **changes}), encoding="utf-8")


def test_valid_package(package_dir: Path) -> None:
    package = check_package(package_dir)
    assert package.synthetic
    assert set(package.tables) == {t.name for t in cs.TABLES}
    assert (package_dir / CASES_FILE).is_file()
    assert not (_root(package_dir) / "chain_cases.json").exists()  # truth stays outside


def test_open_contract_registers_views(package_dir: Path) -> None:
    package, con = open_contract(package_dir)
    with con:
        rows = con.sql("SELECT count(*) FROM delay_events").fetchall()
    assert rows[0][0] == package.row_counts["delay_events"]


def test_optional_stock_may_be_absent(copy: Path) -> None:
    (_root(copy) / cs.STOCK_PROJECTION.file).unlink()
    assert "stock_projection" not in check_package(copy).tables


def test_optional_risk_scores_may_be_absent(copy: Path) -> None:
    (_root(copy) / cs.RISK_SCORES.file).unlink()
    manifest = json.loads((_root(copy) / cs.MANIFEST).read_text("utf-8"))
    counts = {k: v for k, v in manifest["row_counts"].items() if k != "risk_scores"}
    _manifest(copy, row_counts=counts)
    assert "risk_scores" not in check_package(copy).tables


def _null_one_p_late(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("p_late")
    values = [None, *t.column("p_late").to_pylist()[1:]]
    return t.set_column(i, "p_late", pa.array(values, pa.float64()))


def test_risk_scores_p_late_required(copy: Path) -> None:
    _rewrite(copy, "risk_scores", _null_one_p_late)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert any(p.startswith("risk_scores.p_late:") for p in err.value.problems), err.value.problems


def _null_one_model_version(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("model_version")
    values = [None, *t.column("model_version").to_pylist()[1:]]
    return t.set_column(i, "model_version", pa.array(values, pa.string()))


def test_risk_scores_model_version_required(copy: Path) -> None:
    _rewrite(copy, "risk_scores", _null_one_model_version)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert any(p.startswith("risk_scores.model_version:") for p in err.value.problems), (
        err.value.problems
    )


def _unknown_scored_by(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("scored_by")
    values = ["v9_guess", *t.column("scored_by").to_pylist()[1:]]
    return t.set_column(i, "scored_by", pa.array(values, pa.string()))


def test_risk_scores_scored_by_is_an_enum(copy: Path) -> None:
    _rewrite(copy, "risk_scores", _unknown_scored_by)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert any(
        p.startswith("risk_scores.scored_by: unknown values ['v9_guess']")
        for p in err.value.problems
    ), err.value.problems


def _drop_column(t: pa.Table) -> pa.Table:
    return t.drop_columns(["qty_used"])


def _wrong_type(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("qty")
    return t.set_column(i, "qty", pa.array([str(v) for v in t.column("qty").to_pylist()]))


def _duplicate(t: pa.Table) -> pa.Table:
    return pa.concat_tables([t, t.slice(0, 1)])


def _null_required(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("supplier")
    return t.set_column(i, "supplier", pa.array([None] * t.num_rows, pa.string()))


def _unknown_enum(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("date_kind")
    return t.set_column(i, "date_kind", pa.array(["teleport"] * t.num_rows))


@pytest.mark.parametrize(
    ("table", "change", "message"),
    [
        ("delay_events", _drop_column, "delay_events: column qty_used missing"),
        ("po_lines", _wrong_type, "po_lines.qty: type VARCHAR"),
        ("po_lines", _duplicate, "po_lines: 1 duplicated keys"),
        ("po_lines", _null_required, "po_lines.supplier:"),
        ("delay_events", _unknown_enum, "delay_events.date_kind: unknown values ['teleport']"),
    ],
)
def test_defects_are_reported(
    copy: Path, table: str, change: Callable[[pa.Table], pa.Table], message: str
) -> None:
    _rewrite(copy, table, change)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert any(p.startswith(message) for p in err.value.problems), err.value.problems


def test_missing_table_version_and_counts(copy: Path) -> None:
    (_root(copy) / cs.BOM_LINE.file).unlink()
    _manifest(copy, contract_version="1", row_counts={"po_lines": 1})
    with pytest.raises(ContractError) as err:
        check_package(copy)
    problems = err.value.problems
    assert "bom_line.parquet missing" in problems
    assert any(p.startswith("contract_version") for p in problems)
    assert any(p.startswith("po_lines: ") and "manifest says 1" in p for p in problems)


def test_missing_or_broken_manifest(copy: Path) -> None:
    (_root(copy) / cs.MANIFEST).write_text("{", encoding="utf-8")
    with pytest.raises(ContractError, match="not valid JSON"):
        check_package(copy)
    (_root(copy) / cs.MANIFEST).unlink()
    with pytest.raises(ContractError, match="MANIFEST.json missing"):
        check_package(copy)


def test_writer_refuses_a_real_package(copy: Path) -> None:
    _manifest(copy, synthetic=False)
    with pytest.raises(RealDataGuardError):
        write_contract(ChainConfig(), copy)


def test_cli_contract_check(
    package_dir: Path, copy: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["contract-check", "--data-dir", str(package_dir)]) == 0
    assert "contract OK (synthetic)" in capsys.readouterr().out
    (_root(copy) / cs.PO_LINES.file).unlink()
    assert main(["contract-check", "--data-dir", str(copy)]) == 1
    assert "po_lines.parquet missing" in capsys.readouterr().err


def test_valid_synthetic_package_has_no_orphans(package_dir: Path) -> None:
    assert check_package(package_dir).warnings == ()


def _orphan_event(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("n")
    return t.set_column(i, "n", pa.array(["999999", *t.column("n").to_pylist()[1:]]))


def test_orphan_links_are_warnings(copy: Path) -> None:
    _rewrite(copy, "delay_events", _orphan_event)
    package = check_package(copy)
    assert package.warnings == ("delay_events -> po_lines: 1 rows link to nothing",)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"row_counts": None}, "manifest: row_counts missing"),
        ({"synthetic": "yes"}, "manifest: synthetic must be true or false"),
        ({"export_date": "soon"}, "manifest: export_date must be an ISO date"),
    ],
)
def test_manifest_fields(copy: Path, changes: dict[str, object], message: str) -> None:
    _manifest(copy, **changes)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert message in err.value.problems


def test_manifest_must_be_an_object(copy: Path) -> None:
    (_root(copy) / cs.MANIFEST).write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ContractError, match="must be a JSON object"):
        check_package(copy)
    with pytest.raises(RealDataGuardError):
        write_contract(ChainConfig(), copy)


def _nan_qty(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("qty")
    return t.set_column(i, "qty", pa.array([float("nan")] * t.num_rows))


def _empty_item(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("item")
    return t.set_column(i, "item", pa.array([""] * t.num_rows))


@pytest.mark.parametrize("change", [_nan_qty, _empty_item])
def test_nan_and_empty_values_count_as_missing(
    copy: Path, change: Callable[[pa.Table], pa.Table]
) -> None:
    _rewrite(copy, "po_lines", change)
    with pytest.raises(ContractError, match="null or empty values"):
        check_package(copy)


def _same_riga(t: pa.Table) -> pa.Table:
    i = t.schema.get_field_index("md_riga")
    return t.set_column(i, "md_riga", pa.array(["1"] * t.num_rows))


def test_bom_line_key_needs_md_riga(copy: Path) -> None:
    """The same child twice in one BOM (real data, #20) is valid only because md_riga differs."""
    _rewrite(copy, "bom_line", _same_riga)
    with pytest.raises(ContractError) as err:
        check_package(copy)
    assert any(p.startswith("bom_line: ") and "duplicated keys" in p for p in err.value.problems)


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({}, None),  # an old manifest, without run_date / data_through, still opens
        ({"run_date": "2026-11-17", "data_through": "2025-12-31"}, None),
        ({"run_date": "2026-11-17", "data_through": None}, None),
        ({"run_date": "17/11/2026"}, "run_date must be an ISO date"),
        ({"data_through": "2099-01-01"}, "data_through is after export_date"),
    ],
)
def test_manifest_run_date_and_data_through(
    copy: Path, changes: dict[str, object], problem: str | None
) -> None:
    _manifest(copy, **changes)
    if problem is None:
        check_package(copy)
        return
    with pytest.raises(ContractError, match=problem):
        check_package(copy)


@pytest.mark.parametrize(
    ("changes", "through", "last_complete"),
    [
        ({}, None, "export"),  # no run_date: export_date
        # fresh: export_date = run_date, the last complete day is the day before the run
        ({"export_date": "2025-12-31", "run_date": "2025-12-31", "data_through": "2025-12-30"},
         "2025-12-30", "2025-12-30"),
        # stale: export_date = data_through, which is the last complete day
        ({"export_date": "2025-12-20", "run_date": "2026-11-17", "data_through": "2025-12-20"},
         "2025-12-20", "2025-12-20"),
    ],
)  # fmt: skip
def test_contract_data_says_how_far_the_data_reaches(
    copy: Path, changes: dict[str, object], through: str | None, last_complete: str
) -> None:
    _manifest(copy, **changes)
    with ContractData(copy) as data:
        assert data.data_through == (date.fromisoformat(through) if through else None)
        expected = (
            data.export_date if last_complete == "export" else date.fromisoformat(last_complete)
        )
        assert data.last_complete_day == expected
