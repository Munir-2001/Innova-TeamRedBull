"""`ContractData.risk_scores(as_of, scored_by)`: the latest Monday's scores on or before as_of
within one set (the honest set by default), by p_late."""

import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest

from innova_agent.fixtures.chain_tables import (
    RISK_HONEST_SET,
    RISK_IN_SAMPLE_SET,
    RISK_MODEL_VERSION,
    honest_from,
    mondays,
)
from innova_agent.fixtures.chain_world import ChainConfig, World
from innova_agent.fixtures.chain_writer import write_contract
from steps.shared.contract import schema as cs
from steps.shared.data import HONEST_SET, ContractData

CFG = ChainConfig()


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, World]:
    out = tmp_path_factory.mktemp("risk")
    world, _counts = write_contract(CFG, out)
    return out, world


def _scores(data_dir: Path, as_of: date, scored_by: str | None = None) -> list[dict[str, object]]:
    with ContractData(data_dir) as data:
        if scored_by is None:
            return data.risk_scores(as_of)
        return data.risk_scores(as_of, scored_by)


def _honest_mondays(world: World) -> list[date]:
    return [d for d in mondays(world) if d >= honest_from(world)]


def test_default_is_the_honest_set() -> None:
    assert HONEST_SET == RISK_HONEST_SET == "tuned_train_only"
    assert HONEST_SET in cs.RISK_SCORED_BY


def test_latest_monday_on_or_before_as_of_ordered_by_p_late(
    package: tuple[Path, World],
) -> None:
    data_dir, world = package
    weeks = _honest_mondays(world)
    monday = weeks[5]
    for as_of in (monday, monday + timedelta(days=3), monday + timedelta(days=6)):
        rows = _scores(data_dir, as_of)
        assert rows
        assert {r["as_of"] for r in rows} == {monday}
        assert {r["scored_by"] for r in rows} == {HONEST_SET}
        assert {r["model_version"] for r in rows} == {RISK_MODEL_VERSION}
        p = [float(str(r["p_late"])) for r in rows]
        assert p == sorted(p, reverse=True)
    assert {r["as_of"] for r in _scores(data_dir, monday + timedelta(days=7))} == {weeks[6]}


def test_scored_by_selects_the_in_sample_set(package: tuple[Path, World]) -> None:
    data_dir, world = package
    monday = _honest_mondays(world)[5]
    rows = _scores(data_dir, monday, RISK_IN_SAMPLE_SET)
    assert rows
    assert {r["as_of"] for r in rows} == {monday}
    assert {r["scored_by"] for r in rows} == {RISK_IN_SAMPLE_SET}
    assert {r["scored_by"] for r in _scores(data_dir, monday, RISK_HONEST_SET)} == {HONEST_SET}


def test_before_april_only_the_in_sample_set_has_scores(package: tuple[Path, World]) -> None:
    data_dir, world = package
    before = honest_from(world) - timedelta(days=1)
    assert mondays(world)[0] < before  # the in-sample set has Mondays before the honest window
    assert _scores(data_dir, before) == []
    assert _scores(data_dir, before, RISK_HONEST_SET) == []
    in_sample = _scores(data_dir, before, RISK_IN_SAMPLE_SET)
    assert len(in_sample) > 0
    assert all(r["as_of"] <= before for r in in_sample)  # type: ignore[operator]


def test_the_two_sets_differ_on_the_same_monday(package: tuple[Path, World]) -> None:
    data_dir, world = package
    monday = _honest_mondays(world)[5]
    honest = {tuple(r[c] for c in cs.PO_KEY): r["p_late"] for r in _scores(data_dir, monday)}
    in_sample = {
        tuple(r[c] for c in cs.PO_KEY): r["p_late"]
        for r in _scores(data_dir, monday, RISK_IN_SAMPLE_SET)
    }
    assert set(honest) == set(in_sample)
    assert any(honest[k] != in_sample[k] for k in honest)


def test_empty_before_the_first_monday(package: tuple[Path, World]) -> None:
    data_dir, world = package
    first = mondays(world)[0] - timedelta(days=1)
    assert _scores(data_dir, first) == []
    assert _scores(data_dir, first, RISK_IN_SAMPLE_SET) == []


def test_unknown_set_is_empty(package: tuple[Path, World]) -> None:
    data_dir, _world = package
    assert _scores(data_dir, CFG.anchor, "no_such_set") == []


def test_risk_predicted_case_is_first_at_the_anchor_in_both_sets(
    package: tuple[Path, World],
) -> None:
    data_dir, world = package
    case = world.cases["risk_predicted"]
    assert case["as_of"] >= honest_from(world)
    for scored_by in (RISK_HONEST_SET, RISK_IN_SAMPLE_SET):
        rows = _scores(data_dir, CFG.anchor, scored_by)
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
        assert data.risk_scores(CFG.anchor, RISK_IN_SAMPLE_SET) == []
