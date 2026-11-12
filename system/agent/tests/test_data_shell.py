"""`make data-shell` (`innova_agent.data_shell`): read-only SQL on DATA_DIR, table-driven.

"Real" data is a temp copy of the synthetic data with its manifest flags flipped, never real data.
"""

import json
import shutil
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from innova_agent import cli
from innova_agent.data_shell import open_data, run, statements, tables
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.machine import MachineLockError
from steps.shared.contract import schema as cs


@pytest.fixture(scope="module")
def synthetic_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The analytics store + the contract package, as `make seed-synthetic` writes them."""
    out = tmp_path_factory.mktemp("shell") / "data"
    write_dataset(GeneratorConfig(), out)
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def real_dir(synthetic_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("shell-real") / "data"
    shutil.copytree(synthetic_dir, out)
    for manifest in (out / "MANIFEST.json", out / cs.CONTRACT_DIR / cs.MANIFEST):
        loaded = json.loads(manifest.read_text("utf-8"))
        manifest.write_text(json.dumps({**loaded, "synthetic": False}), encoding="utf-8")
    return out


def _files(folder: Path) -> dict[str, float]:
    return {str(p.relative_to(folder)): p.stat().st_mtime for p in folder.rglob("*")}


def test_contract_views_and_the_store_are_listed(synthetic_dir: Path) -> None:
    names = tables(open_data(synthetic_dir))
    assert "po_lines" in names and "delay_events" in names
    assert any(n.startswith("store.") for n in names)


def test_a_select_reads_the_parquet(synthetic_dir: Path) -> None:
    con = open_data(synthetic_dir)
    expected = pq.read_metadata(synthetic_dir / cs.CONTRACT_DIR / "po_lines.parquet").num_rows
    assert con.execute("SELECT count(*) FROM po_lines").fetchall() == [(expected,)]
    assert str(expected) in run(con, "select count(*) from po_lines;")


@pytest.mark.parametrize(
    ("sql", "answer"),
    [
        ("COPY (SELECT 1) TO 'x.csv'", "refused:"),
        ("CREATE TABLE t AS SELECT 1", "refused:"),
        ("DROP VIEW po_lines", "refused:"),
        ("INSERT INTO store.po_lines SELECT * FROM store.po_lines", "refused:"),
        ("SELECT 1 INTO t", "refused:"),
        ("ATTACH 'other.duckdb'", "refused:"),
        ("SET enable_external_access = true", "refused:"),
        ("SELECT 1; DROP VIEW po_lines", "refused:"),
        ("SELECT * FROM read_csv('/etc/hosts')", "error:"),  # outside DATA_DIR
        ("SELECT * FROM no_such_table", "error:"),
        (".schema no_such_table", "unknown table"),
    ],
)
def test_writes_and_outside_files_are_refused(synthetic_dir: Path, sql: str, answer: str) -> None:
    before = _files(synthetic_dir)
    assert run(open_data(synthetic_dir), sql).startswith(answer)
    assert _files(synthetic_dir) == before


def test_a_symlinked_data_dir_opens(synthetic_dir: Path, tmp_path: Path) -> None:
    """The nightly's DATA_DIR is `<output_root>/current`, a symlink to the night's package."""
    current = tmp_path / "current"
    current.symlink_to(synthetic_dir, target_is_directory=True)
    assert "error" not in run(open_data(current), "SELECT count(*) FROM po_lines")


def test_schema_lists_every_column(synthetic_dir: Path) -> None:
    out = run(open_data(synthetic_dir), ".schema po_lines")
    columns = pq.read_schema(synthetic_dir / cs.CONTRACT_DIR / "po_lines.parquet").names
    assert [line.split()[0] for line in out.splitlines()] == columns


@pytest.mark.parametrize(("machine", "opens"), [("laptop", False), ("silver", True)])
def test_the_machine_lock_runs_first(
    real_dir: Path, monkeypatch: pytest.MonkeyPatch, machine: str, opens: bool
) -> None:
    monkeypatch.setenv("MACHINE", machine)
    if opens:
        assert "po_lines" in tables(open_data(real_dir))
    else:
        with pytest.raises(MachineLockError):
            open_data(real_dir)


def test_statements_split_meta_lines_and_sql_on_semicolons() -> None:
    lines = [".tables", "select 1", "  from po_lines;", ".quit", "select 2"]
    assert list(statements(lines)) == [".tables", "select 1\n  from po_lines;", ".quit", "select 2"]


@pytest.mark.parametrize(
    ("argv_sql", "code"), [("SELECT 1", 0), ("DELETE FROM po_lines", 1), ("SELECT nope", 1)]
)
def test_cli_exit_codes(
    synthetic_dir: Path, capsys: pytest.CaptureFixture[str], argv_sql: str, code: int
) -> None:
    assert cli.main(["data-shell", "--data-dir", str(synthetic_dir), "--sql", argv_sql]) == code
    capsys.readouterr()


def test_cli_on_an_empty_folder_and_on_real_data(
    tmp_path: Path, real_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cli.main(["data-shell", "--data-dir", str(tmp_path), "--sql", "SELECT 1"]) == 1
    monkeypatch.setenv("MACHINE", "laptop")
    assert cli.main(["data-shell", "--data-dir", str(real_dir), "--sql", "SELECT 1"]) == 2
