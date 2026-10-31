"""`ContractData.risk_scores(as_of)`: the latest Monday's scores on or before as_of, by p_late."""

import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest

from innova_agent.contract import schema as cs
from innova_agent.data import ContractData
from innova_agent.fixtures.chain_tables import mondays
from innova_agent.fixtures.chain_world import ChainConfig, World
from innova_agent.fixtures.chain_writer import write_contract

CFG = ChainConfig()


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, World]:
    out = tmp_path_factory.mktemp("risk")
    world, _counts = write_contract(CFG, out)
    return out, world


def _scores(data_dir: Path, as_of: date) -> list[dict[str, object]]:
    with ContractData(data_dir) as data:
        return data.risk_scores(as_of)


def test_latest_monday_on_or_before_as_of_ordered_by_p_late(
    package: tuple[Path, World],
) -> None:
    data_dir, world = package
    weeks = mondays(world)
    monday = weeks[20]
    for as_of in (monday, monday + timedelta(days=3), monday + timedelta(days=6)):
        rows = _scores(data_dir, as_of)
        assert rows
        assert {r["as_of"] for r in rows} == {monday}
        p = [float(str(r["p_late"])) for r in rows]
        assert p == sorted(p, reverse=True)
    assert {r["as_of"] for r in _scores(data_dir, monday + timedelta(days=7))} == {weeks[21]}


def test_empty_before_the_first_monday(package: tuple[Path, World]) -> None:
    data_dir, world = package
    assert _scores(data_dir, mondays(world)[0] - timedelta(days=1)) == []


def test_risk_predicted_case_is_first_at_the_anchor(package: tuple[Path, World]) -> None:
    data_dir, world = package
    case = world.cases["risk_predicted"]
    rows = _scores(data_dir, CFG.anchor)
    assert rows[0]["as_of"] == CFG.anchor
    assert tuple(rows[0][c] for c in cs.PO_KEY) == tuple(case[c] for c in cs.PO_KEY)
    assert rows[0]["p_late"] == 0.85
    assert float(str(rows[1]["p_late"])) < 0.85


def test_empty_without_the_table(package: tuple[Path, World], tmp_path: Path) -> None:
    data_dir, _world = package
    copy = tmp_path / "data"
    shutil.copytree(data_dir, copy)
    (copy / cs.CONTRACT_DIR / cs.RISK_SCORES.file).unlink()
    with ContractData(copy) as data:
        assert "risk_scores" not in data.tables
        assert data.risk_scores(CFG.anchor) == []
