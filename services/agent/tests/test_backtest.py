"""Backtest over synthetic data: runs end to end, aggregates only, plausible ranges."""

from datetime import date
from pathlib import Path

import pytest

from innova_agent.engine.backtest import render_markdown, run_backtest
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.service import ReadService
from innova_agent.readmodel.store import DataStore


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> ReadService:
    out = tmp_path_factory.mktemp("backtest")
    write_dataset(GeneratorConfig(), out)
    return ReadService(DataStore(out), RulesConfig())


def test_backtest_reports_aggregates(service: ReadService) -> None:
    result = run_backtest(service, date(2025, 4, 1), date(2025, 6, 30))

    assert result.working_days > 50
    assert result.follow_ups > 0 and result.lines_triggered > 0
    assert 0.0 <= result.recall_late <= 1.0 and 0.0 <= result.noise_on_time <= 1.0
    assert result.per_day == pytest.approx(result.follow_ups / result.working_days)
    assert sum(result.by_trigger.values()) == result.follow_ups
    assert result.lines_later_late >= result.late_triggered


def test_report_is_aggregates_only(service: ReadService, tmp_path: Path) -> None:
    result = run_backtest(service, date(2025, 4, 1), date(2025, 4, 30))
    text = render_markdown(result)
    assert "# Backtest" in text and "Recall" in text
    for forbidden in ("@", "19010", "Spett", "Gentile"):  # no addresses, accounts or mail text
        assert forbidden not in text
