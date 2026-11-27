"""Stock in the tools (#1): `stock_and_supply` reads the engine's own reading for the delayed
line, and `propose_action` says in its trace what was used: the balance and its day (always "our
estimate"), or why the stock is unknown. Fake provider, synthetic package."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from innova_agent.api.localize import STOCK_UNKNOWN_REASON, Localized, trace_text
from innova_agent.config import get_settings
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import stock_and_supply
from innova_agent.tools._common import po_ref
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import StockAndSupplyInput, StockAndSupplyOutput
from innova_agent.tools.propose_action import STOCK_UNKNOWN, stock_trace
from steps.s05_stock_and_other_supply.stock import STOCK_NOTES
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.schema import EngineConfig
from tests.tools_helpers import event_of_case, load_cases, make_package

OFF = EngineConfig(margin_t2=get_settings().margin_t2, stock_mode="off")
ON = replace(OFF, stock_mode="on")
DAY = date(2025, 6, 9)
L = Localized


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def data_on(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir, ON) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def data_off(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir, OFF) as adapter:
        yield adapter


@pytest.fixture(scope="module")
def items_on(data_on: ContractData) -> list[DayItem]:
    days = sorted({e["as_of"] for e in data_on.events()})
    options = PipelineOptions(include_predicted=False)
    return [i for day in days for i in run_daily_triage(data_on, day, options).items]


def _supply(**stock: Any) -> StockAndSupplyOutput:
    return StockAndSupplyOutput(as_of=DAY, sources=(), item="CP0001AA", supply=(), **stock)


# ---- stock_and_supply ---------------------------------------------------------------------------
def test_the_tool_and_the_engine_never_disagree(items_on: list[DayItem]) -> None:
    """Every event of the package through the fixed chain: the tool's stock is the impact's."""
    assert items_on
    for item in items_on:
        supply, summary = item.supply, item.impact.summary
        assert (
            supply.stock,
            supply.stock_on_hand,
            supply.stock_overdue_qty,
            supply.stock_day,
            supply.stock_note,
        ) == (
            summary.stock_qty,
            summary.stock_on_hand,
            summary.stock_overdue_qty,
            summary.stock_day,
            summary.stock_note,
        )
        assert supply.stock_known is (supply.stock_note in ("ok", "negative"))
    notes = {i.supply.stock_note for i in items_on}
    assert notes <= set(STOCK_NOTES) and "ok" in notes and len(notes) > 1


def test_mode_off_keeps_the_former_output(data_off: ContractData, cases: dict[str, Any]) -> None:
    ctx = ToolContext(data=data_off)
    for case, known in (("stock_covered", True), ("stock_short", True), ("stock_unknown", False)):
        event = event_of_case(ctx, cases, case)
        args = StockAndSupplyInput(item=event["item"], as_of=event["as_of"], exclude=po_ref(event))
        out = stock_and_supply.run(ctx, args)

        assert out.stock == data_off.stock(event["item"], event["as_of"])
        assert out.stock_known is known
        assert (out.stock_on_hand, out.stock_overdue_qty, out.stock_day, out.stock_note) == (
            None,
            None,
            None,
            None,
        )
        assert data_off.stock_reading(event["item"], event["as_of"], po_ref(event).key) is None


def test_without_the_delayed_line_the_stock_is_unknown(
    data_on: ContractData, cases: dict[str, Any]
) -> None:
    ctx = ToolContext(data=data_on)
    event = event_of_case(ctx, cases, "stock_covered")
    with_line = stock_and_supply.run(
        ctx, StockAndSupplyInput(item=event["item"], as_of=event["as_of"], exclude=po_ref(event))
    )
    without = stock_and_supply.run(
        ctx, StockAndSupplyInput(item=event["item"], as_of=event["as_of"])
    )

    assert with_line.stock_known and with_line.stock_note == "ok" and with_line.stock
    assert (without.stock, without.stock_known) == (None, False)
    assert without.stock_note == "unknown_item_mismatch"  # no PO line: no warehouse to read


def test_the_reading_is_the_same_on_both_paths(package_dir: Path, data_on: ContractData) -> None:
    with ContractData(package_dir, ON, fast=False) as slow:
        for event in data_on.events():
            key = po_ref(event).key
            first = data_on.stock_reading(event["item"], event["as_of"], key)
            assert first == data_on.stock_supply(int(event["event_id"]))
            assert data_on.stock_reading(f" {event['item'].lower()} ", event["as_of"], key) == first
            assert slow.stock_reading(event["item"], event["as_of"], key) == first


# ---- propose_action trace -----------------------------------------------------------------------
KNOWN = {"stock_known": True, "stock_day": DAY, "stock_note": "ok"}
TRACE = {
    "mode off, snapshot known: nothing is said": (_supply(stock=40.0, stock_known=True), []),
    "mode off, unknown": (_supply(stock=None, stock_known=False), [STOCK_UNKNOWN]),
    "known": (
        _supply(stock=40.0, stock_on_hand=40.0, stock_overdue_qty=0.0, **KNOWN),
        ["stock on hand: 40 (our estimate, balance of 2025-06-09)"],
    ),
    "known, zero": (
        _supply(stock=0.0, stock_on_hand=0.0, stock_overdue_qty=0.0, **KNOWN),
        ["stock on hand: 0 (our estimate, balance of 2025-06-09)"],
    ),
    "known, reduced by overdue needs": (
        _supply(stock=25.5, stock_on_hand=40.0, stock_overdue_qty=14.5, **KNOWN),
        ["stock on hand: 40 (our estimate, balance of 2025-06-09); after overdue needs: 25.5"],
    ),
    "known, all owed to overdue needs": (
        _supply(stock=0.0, stock_on_hand=40.0, stock_overdue_qty=90.0, **KNOWN),
        ["stock on hand: 40 (our estimate, balance of 2025-06-09); after overdue needs: 0"],
    ),
    "negative": (
        _supply(stock=0.0, stock_on_hand=-12.5, stock_overdue_qty=0.0,
                **(KNOWN | {"stock_note": "negative"})),
        ["stock on hand: negative, counted as 0 (our estimate, balance of 2025-06-09)"],
    ),
    "unknown, with the reason": (
        _supply(stock=None, stock_known=False, stock_note="unknown_overlap"),
        ["stock unknown: worst case (unknown_overlap)"],
    ),
}  # fmt: skip


@pytest.mark.parametrize(("supply", "expected"), TRACE.values(), ids=TRACE.keys())
def test_stock_trace(supply: StockAndSupplyOutput, expected: list[str]) -> None:
    assert stock_trace(supply) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "stock on hand: 1250.5 (our estimate, balance of 2025-06-09)",
            L(
                it="giacenza: 1.250,5 (nostra stima, saldo del 09/06/2025)",
                en="stock on hand: 1,250.5 (our estimate, balance of 09/06/2025)",
            ),
        ),
        (
            "stock on hand: 40 (our estimate, balance of 2025-06-09); after overdue needs: 25.5",
            L(
                it="giacenza: 40 (nostra stima, saldo del 09/06/2025); "
                "dopo i fabbisogni scaduti: 25,5",
                en="stock on hand: 40 (our estimate, balance of 09/06/2025); "
                "after overdue needs: 25.5",
            ),
        ),
        (
            "stock on hand: negative, counted as 0 (our estimate, balance of 2025-06-09)",
            L(
                it="giacenza negativa: contata come 0 (nostra stima, saldo del 09/06/2025)",
                en="stock on hand negative: counted as 0 (our estimate, balance of 09/06/2025)",
            ),
        ),
        (
            "stock unknown: worst case (unknown_overlap)",
            L(
                it="giacenza sconosciuta: caso peggiore (una riga d'ordine dell'articolo è "
                "ricevuta in parte)",
                en="stock unknown: worst case (a PO line of the item is partly received)",
            ),
        ),
    ],
)
def test_trace_lines_in_both_languages(line: str, expected: Localized) -> None:
    assert trace_text(line) == expected


def test_every_unknown_note_has_a_reason_text() -> None:
    unknown = {n for n in STOCK_NOTES if n.startswith("unknown_")}
    assert set(STOCK_UNKNOWN_REASON) == unknown
    for note in unknown:
        text = trace_text(f"stock unknown: worst case ({note})")
        assert note not in text.it and note not in text.en


def test_the_chain_puts_one_stock_line_in_every_trace(items_on: list[DayItem]) -> None:
    for item in items_on:
        lines = [t for t in item.proposal.trace if t.startswith("stock")]
        assert lines == stock_trace(item.supply) and len(lines) == 1
        assert trace_text(lines[0]).it != lines[0]  # every line is one the app can translate
        assert lines[0].startswith(STOCK_UNKNOWN) is not item.supply.stock_known
