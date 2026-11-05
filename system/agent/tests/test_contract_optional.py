"""Optional contract parts of 3 Nov (#7 / #12): the optional column `item_master.ar_famprod`, the
`time_terms` table (non-negative terms) and the `email_bodies` table."""

import json
import shutil
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package, open_contract
from steps.shared.nightly.export import to_arrow


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture
def copy(package_dir: Path, tmp_path: Path) -> Path:
    shutil.copytree(package_dir, tmp_path / "data")
    return tmp_path / "data"


def _path(data: Path, spec: cs.TableSpec) -> Path:
    return data / cs.CONTRACT_DIR / spec.file


def _drop_famprod(data: Path) -> None:
    path = _path(data, cs.ITEM_MASTER)
    pq.write_table(pq.read_table(path).drop_columns(["ar_famprod"]), path)


@pytest.mark.parametrize("materialize", [True, False])
def test_item_master_without_ar_famprod_passes_and_reads_as_null(
    copy: Path, materialize: bool
) -> None:
    _drop_famprod(copy)
    check_package(copy)
    _package, con = open_contract(copy, materialize=materialize)
    with con:
        rows = con.sql("SELECT count(*), count(ar_famprod) FROM item_master").fetchall()
    assert rows[0][0] > 0 and rows[0][1] == 0


def test_a_required_column_is_still_required(copy: Path) -> None:
    path = _path(copy, cs.ITEM_MASTER)
    pq.write_table(pq.read_table(path).drop_columns(["ar_coddb"]), path)
    with pytest.raises(ContractError) as info:
        check_package(copy)
    assert "item_master: column ar_coddb missing" in info.value.problems


@pytest.mark.parametrize("column", ["t2_median_days", "t2_p80_days", "n_links"])
def test_negative_time_terms_are_refused(copy: Path, column: str) -> None:
    path = _path(copy, cs.TIME_TERMS)
    table = pq.read_table(path)
    i = table.schema.get_field_index(column)
    kind = table.schema.field(i).type
    negative = pa.array([-1] * table.num_rows, pa.int64()).cast(kind)
    pq.write_table(table.set_column(i, column, negative), path)
    with pytest.raises(ContractError) as info:
        check_package(copy)
    assert f"time_terms.{column}: {table.num_rows} negative values" in info.value.problems


def test_time_terms_and_email_bodies_are_optional(copy: Path) -> None:
    root = copy / cs.CONTRACT_DIR
    manifest = json.loads((root / cs.MANIFEST).read_text("utf-8"))
    for spec in (cs.TIME_TERMS, cs.EMAIL_BODIES):
        (root / spec.file).unlink()
        manifest["row_counts"].pop(spec.name)
    (root / cs.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    package = check_package(copy)
    assert "time_terms" not in package.tables and "email_bodies" not in package.tables


def test_synthetic_families_and_terms(package_dir: Path) -> None:
    _package, con = open_contract(package_dir)
    with con:
        terms = con.sql(
            "SELECT family, t2_median_days, t2_p80_days FROM time_terms ORDER BY 1"
        ).fetchall()
        fams = con.sql(
            "SELECT ar_makebuy, count(ar_famprod), count(*) FROM item_master GROUP BY 1 ORDER BY 1"
        ).fetchall()
        without_terms = con.sql(
            "SELECT count(*) FROM item_master WHERE ar_famprod IS NOT NULL "
            "AND ar_famprod NOT IN (SELECT family FROM time_terms)"
        ).fetchall()
    assert terms == [("AH", 5.0, 14.0), ("CH", 11.0, 32.0), ("FC", 2.0, 8.0), ("HP", 2.0, 8.0)]
    bought, made = fams
    assert bought[0] == "B" and bought[1] == 0  # bought components have no family
    assert made[0] == "M" and made[1] == made[2]  # every produced item has one
    assert without_terms[0][0] > 0  # the KT family has no terms: T2 falls back to 0


def test_synthetic_email_bodies_cover_every_event_email(package_dir: Path) -> None:
    _package, con = open_contract(package_dir)
    with con:
        missing = con.sql(
            "SELECT count(DISTINCT email_id) FROM delay_events "
            "WHERE email_id NOT IN (SELECT email_id FROM email_bodies)"
        ).fetchall()
        lengths = con.sql(
            "SELECT min(length(body)), max(length(body)) FROM email_bodies"
        ).fetchall()
    assert missing[0][0] == 0
    assert lengths[0][0] > 0 and lengths[0][1] < 400  # short fake texts


def test_an_optional_column_the_view_lacks_is_exported_as_null() -> None:
    columns = [c for c, _ in cs.ITEM_MASTER.columns if c != "ar_famprod"]
    table = to_arrow(cs.ITEM_MASTER, columns, [tuple(f"{c}-1" for c in columns)])
    assert table.column("ar_famprod").to_pylist() == [None]
    assert table.schema == cs.ITEM_MASTER.schema
