"""`last_day_with_items`: Today's default day = the last day on or before the last complete day
whose daily run has an item. Checked against the daily run itself on the generated fixtures, and
on a stub where only chosen days have predicted lines."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline import run as run_module
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import last_day_with_items, run_daily_triage
from steps.s08_supplier_score.predicted import Selection
from steps.shared.data.contract_data import ContractData

EXPORT = ChainConfig().export_date
NO_PREDICTED = PipelineOptions(risk_top_k=0)
ANNOUNCED_ONLY = PipelineOptions(include_predicted=False)


@pytest.fixture(scope="module")
def data(tmp_path_factory: pytest.TempPathFactory) -> Any:
    out = tmp_path_factory.mktemp("item-days")
    write_contract(ChainConfig(), out)
    with ContractData(out) as opened:
        yield opened


def by_the_run(data: ContractData, through: date, options: PipelineOptions) -> date | None:
    """The same answer the slow way: the daily run of each day, walking back."""
    day = through
    while day >= ChainConfig().start:
        if run_daily_triage(data, day, options).items:
            return day
        day -= timedelta(days=1)
    return None


@pytest.mark.parametrize(
    ("through", "options"),
    [
        (EXPORT, PipelineOptions()),  # the week's risk list still has open lines
        (EXPORT, NO_PREDICTED),  # no predicted line: back to the last email day
        (EXPORT, ANNOUNCED_ONLY),
        (ChainConfig().anchor, PipelineOptions()),  # an email day itself
        (ChainConfig().anchor + timedelta(days=1), NO_PREDICTED),
        (ChainConfig().start - timedelta(days=1), PipelineOptions()),  # before any data: None
    ],
)
def test_equals_the_daily_run(data: ContractData, through: date, options: PipelineOptions) -> None:
    assert last_day_with_items(data, through, options) == by_the_run(data, through, options)


def test_never_after_through(data: ContractData) -> None:
    for through in (EXPORT, EXPORT - timedelta(days=40), ChainConfig().anchor):
        found = last_day_with_items(data, through, NO_PREDICTED)
        assert found is not None and found <= through


@dataclass
class StubData:
    """Events on `event_days`; the predicted selection keeps a line on `predicted_days`, and the
    risk list starts on `list_from`."""

    event_days: tuple[date, ...]
    predicted_days: tuple[date, ...] = ()
    list_from: date | None = date(2025, 1, 6)

    def events(self) -> list[dict[str, Any]]:
        return [{"event_id": i, "as_of": d} for i, d in enumerate(self.event_days, start=1)]


D = date(2025, 12, 31)


@pytest.mark.parametrize(
    ("stub", "expected"),
    [
        (StubData(event_days=(D,)), D),
        (StubData(event_days=(D - timedelta(days=14),)), D - timedelta(days=14)),
        (
            StubData(event_days=(D - timedelta(days=14),), predicted_days=(D - timedelta(days=1),)),
            D - timedelta(days=1),
        ),
        (
            StubData(event_days=(D + timedelta(days=1),)),
            None,
        ),  # an event after `through` is not read
        (StubData(event_days=(), predicted_days=(D - timedelta(days=3),)), D - timedelta(days=3)),
        (StubData(event_days=(), list_from=None), None),
        (StubData(event_days=(), list_from=D - timedelta(days=5)), None),
    ],
)
def test_walk_back(stub: StubData, expected: date | None, monkeypatch: pytest.MonkeyPatch) -> None:
    def select(_data: StubData, day: date, _options: PipelineOptions) -> Selection:
        listed = stub.list_from is not None and day >= stub.list_from
        lines: Any = ("line",) if day in stub.predicted_days else ()
        return Selection(scoring_date=stub.list_from if listed else None, lines=lines)

    monkeypatch.setattr(run_module, "select_predicted", select)
    assert last_day_with_items(stub, D, PipelineOptions()) == expected  # type: ignore[arg-type]
