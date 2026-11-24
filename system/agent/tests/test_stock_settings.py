"""The stock settings (#1): off by default everywhere (engine, app, CLI), and part of a
simulation's identity."""

from datetime import date
from pathlib import Path

import pytest

from innova_agent import cli
from innova_agent.config import get_settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.nightly.simulate import SimConfig, config_record, sim_id_of, sim_identity
from innova_agent.whereami import describe
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.schema import EngineConfig


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


def _use(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def test_defaults_are_off() -> None:
    cfg = EngineConfig()
    assert (cfg.stock_mode, cfg.stock_max_age_days, cfg.stock_overdue) == ("off", 3, True)
    settings = get_settings()
    assert (settings.stock_mode, settings.stock_max_age_days) == ("off", 3)


@pytest.mark.parametrize(
    ("env", "mode", "age"),
    [({}, "off", 3), ({"STOCK_MODE": "on"}, "on", 3), ({"STOCK_MAX_AGE_DAYS": "1"}, "off", 1)],
)
def test_the_app_engine_takes_the_setting(
    package: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], mode: str, age: int
) -> None:
    _use(monkeypatch, **env)
    with ContractData(package) as data:
        assert (data.config.stock_mode, data.config.stock_max_age_days) == (mode, age)
        assert data.config.stock_overdue is True


def test_an_unknown_mode_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, STOCK_MODE="snapshot")
    with pytest.raises(ValueError, match="stock_mode"):
        get_settings()


@pytest.mark.parametrize(
    ("argv", "stock", "no_overdue"),
    [([], None, False), (["--stock", "on"], "on", False), (["--stock", "off"], "off", False),
     (["--stock", "on", "--no-stock-overdue"], "on", True)],
)  # fmt: skip
def test_impact_run_flag(argv: list[str], stock: str | None, no_overdue: bool) -> None:
    args = cli.build_parser().parse_args(["impact-run", "--out", "x", *argv])
    assert (args.stock, args.no_stock_overdue) == (stock, no_overdue)


def test_whereami_shows_the_mode(monkeypatch: pytest.MonkeyPatch, package: Path) -> None:
    _use(monkeypatch, DATA_DIR=str(package))
    assert "STOCK_MODE       off" in describe(get_settings()).lines
    _use(monkeypatch, STOCK_MODE="on")
    assert "STOCK_MODE       on (max age 3 days)" in describe(get_settings()).lines


def test_the_simulation_identity_knows_the_stock_mode(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = SimConfig(package, tmp_path / "root", date(2025, 6, 15), date(2025, 6, 17))
    off = config_record(cfg)
    assert (off["stock_mode"], off["stock_max_age_days"], off["stock_overdue"]) == ("off", 3, True)
    off_id = sim_id_of(sim_identity(cfg))
    _use(monkeypatch, STOCK_MODE="on")
    on = config_record(cfg)
    assert on["stock_mode"] == "on" and on != off
    assert sim_id_of(sim_identity(cfg)) != off_id
    _use(monkeypatch, STOCK_MAX_AGE_DAYS="5")
    assert config_record(cfg) != on
