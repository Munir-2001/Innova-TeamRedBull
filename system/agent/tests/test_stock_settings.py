"""The stock settings (#1): on by default everywhere since 27 Nov 2026 (engine, app, CLI), with
the overlap, item and backfill rules, and part of a simulation's identity."""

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


def test_defaults_are_on() -> None:
    cfg = EngineConfig()
    assert (cfg.stock_mode, cfg.stock_max_age_days, cfg.stock_overdue) == ("on", 3, True)
    assert (cfg.stock_overlap, cfg.stock_item, cfg.stock_backfill) == ("net", "po_line", "on")
    settings = get_settings()
    assert (settings.stock_mode, settings.stock_max_age_days) == ("on", 3)
    assert (settings.stock_overlap, settings.stock_item, settings.stock_backfill) == (
        "net",
        "po_line",
        "on",
    )
    # 27 Nov 2026 follow-up: working-day age, overdue demand and overdue supply age limits
    assert (cfg.stock_max_age_basis, cfg.stock_overdue_max_days) == ("working", 180)
    assert cfg.overdue_supply_max_days is None  # engine default: every open line (parity)
    assert (settings.stock_max_age_basis, settings.stock_overdue_max_days) == ("working", 180)
    assert settings.overdue_supply_max_days == 60


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, ("working", 180, 60)),
        ({"STOCK_MAX_AGE_BASIS": "calendar"}, ("calendar", 180, 60)),
        ({"STOCK_OVERDUE_MAX_DAYS": "0"}, ("working", None, 60)),  # 0 = no limit
        ({"OVERDUE_SUPPLY_MAX_DAYS": "0"}, ("working", 180, None)),
    ],
)
def test_the_app_engine_takes_the_age_limits(
    package: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    expected: tuple[str, int | None, int | None],
) -> None:
    _use(monkeypatch, **env)
    with ContractData(package) as data:
        cfg = data.config
        assert (
            cfg.stock_max_age_basis,
            cfg.stock_overdue_max_days,
            cfg.overdue_supply_max_days,
        ) == expected


@pytest.mark.parametrize(
    ("env", "mode", "age"),
    [({}, "on", 3), ({"STOCK_MODE": "off"}, "off", 3), ({"STOCK_MAX_AGE_DAYS": "1"}, "on", 1)],
)
def test_the_app_engine_takes_the_setting(
    package: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], mode: str, age: int
) -> None:
    _use(monkeypatch, **env)
    with ContractData(package) as data:
        assert (data.config.stock_mode, data.config.stock_max_age_days) == (mode, age)
        assert data.config.stock_overdue is True


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, ("net", "po_line", "on")),
        ({"STOCK_OVERLAP": "unknown"}, ("unknown", "po_line", "on")),
        ({"STOCK_ITEM": "event"}, ("net", "event", "on")),
        ({"STOCK_BACKFILL": "off"}, ("net", "po_line", "off")),
    ],
)
def test_the_app_engine_takes_the_stock_rules(
    package: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    expected: tuple[str, str, str],
) -> None:
    _use(monkeypatch, **env)
    with ContractData(package) as data:
        cfg = data.config
        assert (cfg.stock_overlap, cfg.stock_item, cfg.stock_backfill) == expected


@pytest.mark.parametrize("name", ["STOCK_OVERLAP", "STOCK_ITEM", "STOCK_BACKFILL"])
def test_an_unknown_stock_rule_is_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    _use(monkeypatch, **{name: "sometimes"})
    with pytest.raises(ValueError, match=name.lower()):
        get_settings()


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
    assert (
        "STOCK_MODE       on (max age 3 days; overlap net, item po_line, backfill on)"
        in describe(get_settings()).lines
    )
    _use(monkeypatch, STOCK_MODE="off")
    assert "STOCK_MODE       off" in describe(get_settings()).lines


def test_the_simulation_identity_knows_the_stock_mode(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = SimConfig(package, tmp_path / "root", date(2025, 6, 15), date(2025, 6, 17))
    on = config_record(cfg)
    assert (on["stock_mode"], on["stock_max_age_days"], on["stock_overdue"]) == ("on", 3, True)
    assert (on["stock_overlap"], on["stock_item"], on["stock_backfill"]) == ("net", "po_line", "on")
    on_id = sim_id_of(sim_identity(cfg))
    _use(monkeypatch, STOCK_MODE="off")
    off = config_record(cfg)
    assert off["stock_mode"] == "off" and on != off
    assert sim_id_of(sim_identity(cfg)) != on_id
    _use(monkeypatch, STOCK_MAX_AGE_DAYS="5")
    assert config_record(cfg) != off
    for name, value in (("STOCK_OVERLAP", "unknown"), ("STOCK_ITEM", "event"),
                        ("STOCK_BACKFILL", "off")):  # fmt: skip
        _use(monkeypatch, STOCK_MODE="on", STOCK_MAX_AGE_DAYS="3", **{name: value})
        assert config_record(cfg) != on
        monkeypatch.delenv(name)


@pytest.mark.parametrize(
    ("env", "expected"),
    [({}, ()), ({"STOCK_WAREHOUSES": ""}, ()), ({"STOCK_WAREHOUSES": " t001, 1 "}, ("1", "T001"))],
)
def test_the_app_engine_takes_the_usable_warehouses(
    package: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    expected: tuple[str, ...],
) -> None:
    """STOCK_WAREHOUSES (29 Nov 2026): empty (default) = every warehouse of the table."""
    _use(monkeypatch, **env)
    assert EngineConfig().stock_warehouses == ()
    with ContractData(package) as data:
        assert data.config.stock_warehouses == expected


def test_the_usable_warehouses_enter_the_simulation_identity_only_when_set(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = SimConfig(package, tmp_path / "root", date(2025, 6, 15), date(2025, 6, 17))
    _use(monkeypatch, STOCK_WAREHOUSES="")
    plain, plain_id = config_record(cfg), sim_id_of(sim_identity(cfg))
    assert "stock_warehouses" not in plain  # earlier simulations keep their id
    _use(monkeypatch, STOCK_WAREHOUSES="1")
    assert config_record(cfg)["stock_warehouses"] == "1"
    assert sim_id_of(sim_identity(cfg)) != plain_id
