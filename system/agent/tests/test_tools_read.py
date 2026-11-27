"""The read tools on the synthetic package: read_email, find_po_line, supplier_history,
stock_and_supply. Assertions on counts, keys and dates; never a printed row."""

import statistics
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from innova_agent.tools import find_po_line, read_email, registry, stock_and_supply
from innova_agent.tools import supplier_history as sh
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    FindPoLineInput,
    PoLineRef,
    ReadEmailInput,
    StockAndSupplyInput,
    SupplierHistoryInput,
    ToolErrorOutput,
)
from steps.s04_new_date.arrival import reslip
from steps.shared.contract import schema as cs
from steps.shared.data.base import AsOfError
from steps.shared.engine.schema import EngineConfig
from tests.tools_helpers import (
    Row,
    assert_no_truth,
    event_of_case,
    events_of_case,
    load_cases,
    make_ctx,
    make_package,
)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def ctx(package_dir: Path) -> Iterator[ToolContext]:
    context = make_ctx(package_dir)
    yield context
    context.data.close()


@pytest.fixture(scope="module")
def po_lines(package_dir: Path) -> list[Row]:
    rows: list[Row] = pq.read_table(
        package_dir / cs.CONTRACT_DIR / cs.BY_NAME["po_lines"].file
    ).to_pylist()
    return rows


def _ref(key: list[str]) -> PoLineRef:
    a, s, n, r = key
    return PoLineRef(a=a, s=s, n=n, r=r)


# ---------------------------------------------------------------- read_email
def test_read_email_returns_the_engine_events_of_the_email(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    email_id = cases["fan_out"]["email_id"]
    out = read_email.run(ctx, ReadEmailInput(email_id=email_id))
    assert out.email_id == email_id and out.sources == ("delay_events", "po_lines")
    assert len(out.events) == len(cases["fan_out"]["components"])
    assert {e.po_line.key for e in out.events} == {
        _ref(k).key for k in cases["fan_out"]["po_lines"]
    }
    assert all(e.as_of == out.as_of and e.email_id == email_id for e in out.events)
    assert all(e.match_confidence == "high" and e.date_kind == "arrival" for e in out.events)
    assert_no_truth(out)


def test_read_email_as_of_refuses_an_email_sent_later(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    email_id = cases["fan_out"]["email_id"]
    sent = read_email.run(ctx, ReadEmailInput(email_id=email_id)).as_of
    assert read_email.run(ctx, ReadEmailInput(email_id=email_id, as_of=sent)).as_of == sent
    with pytest.raises(AsOfError):
        read_email.run(ctx, ReadEmailInput(email_id=email_id, as_of=sent - timedelta(days=1)))
    err = registry.call(
        ctx, "read_email", {"email_id": email_id, "as_of": (sent - timedelta(days=1)).isoformat()}
    )
    assert isinstance(err, ToolErrorOutput) and err.error == "AsOfError"
    assert ctx.traces[-1].tool == "read_email" and ctx.traces[-1].ok is False


def test_read_email_unknown_email_is_a_lookup_error(ctx: ToolContext) -> None:
    with pytest.raises(LookupError):
        read_email.run(ctx, ReadEmailInput(email_id="no-such-email"))


def test_read_email_carries_the_split_fields(ctx: ToolContext, cases: dict[str, Any]) -> None:
    out = read_email.run(ctx, ReadEmailInput(email_id=cases["partial_split"]["email_id"]))
    (event,) = out.events
    assert event.split_status == "split" and event.qty_now is not None
    assert event.date_now is not None and event.date_now <= event.new_date


# ---------------------------------------------------------------- find_po_line
def test_find_po_line_by_email_gives_the_linked_lines(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    events = events_of_case(ctx, cases, "fan_out")
    out = find_po_line.run(
        ctx, FindPoLineInput(email_id=cases["fan_out"]["email_id"], as_of=events[0]["as_of"])
    )
    assert out.as_of == events[0]["as_of"] and len(out.candidates) == len(events)
    assert {c.po_line.key for c in out.candidates} == {
        _ref(k).key for k in cases["fan_out"]["po_lines"]
    }
    for c in out.candidates:
        assert c.match_level == "event_link" and c.match_confidence == "high"
        assert c.open_qty == c.qty and c.d_order <= out.as_of <= c.d_original
        assert c.order_code is not None and c.order_code.startswith(f"O{c.po_line.a}")
    assert_no_truth(out)


def test_find_po_line_by_email_keeps_the_medium_confidence(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "medium_confidence")
    out = find_po_line.run(ctx, FindPoLineInput(email_id=event["email_id"], as_of=event["as_of"]))
    assert len(out.candidates) == 1 and out.candidates[0].match_confidence == "medium"


def test_find_po_line_by_order_number_and_item(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "ship_date")
    key = _ref(cases["ship_date"]["po_line"])
    by_order = find_po_line.run(ctx, FindPoLineInput(order_n=key.n, as_of=event["as_of"]))
    assert len(by_order.candidates) == 1
    assert by_order.candidates[0].match_level == "order_lookup"
    assert by_order.candidates[0].match_confidence == "medium"
    assert by_order.candidates[0].po_line == key
    by_item = find_po_line.run(
        ctx, FindPoLineInput(order_n=key.n, item=cases["ship_date"]["item"], as_of=event["as_of"])
    )
    assert len(by_item.candidates) == 1
    assert by_item.candidates[0].match_level == "order_item_lookup"
    assert by_item.candidates[0].match_confidence == "medium"
    none = find_po_line.run(ctx, FindPoLineInput(order_n="0", as_of=event["as_of"]))
    assert none.candidates == ()


def test_find_po_line_several_lines_are_low_confidence(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    events = events_of_case(ctx, cases, "order_level")
    key = _ref(cases["order_level"]["po_lines"][0])
    out = find_po_line.run(ctx, FindPoLineInput(order_n=key.n, as_of=events[0]["as_of"]))
    assert len(out.candidates) == len(cases["order_level"]["po_lines"]) >= 2
    assert {c.match_confidence for c in out.candidates} == {"low"}


def test_find_po_line_blanks_the_receipt_after_as_of(ctx: ToolContext, po_lines: list[Row]) -> None:
    line = next(
        r
        for r in po_lines
        if r["d_received"] is not None
        and (r["qty_received"] or 0) > 0
        and r["d_order"] < r["d_received"]
    )
    before = find_po_line.run(
        ctx,
        FindPoLineInput(
            order_n=line["n"], item=line["item"], as_of=line["d_received"] - timedelta(days=1)
        ),
    )
    after = find_po_line.run(
        ctx,
        FindPoLineInput(
            order_n=line["n"], item=line["item"], as_of=line["d_received"] + timedelta(days=1)
        ),
    )
    assert len(before.candidates) == len(after.candidates) == 1
    assert before.candidates[0].open_qty == line["qty"]
    assert after.candidates[0].open_qty == line["qty"] - line["qty_received"]
    not_yet = find_po_line.run(
        ctx,
        FindPoLineInput(
            order_n=line["n"], item=line["item"], as_of=line["d_order"] - timedelta(days=1)
        ),
    )
    assert not_yet.candidates == ()


def test_find_po_line_input_needs_one_way() -> None:
    with pytest.raises(ValueError, match="email_id"):
        FindPoLineInput(as_of=date(2025, 6, 1))


# ---------------------------------------------------------------- supplier_history
def _hand_history(po_lines: list[Row], supplier: str, as_of: date) -> tuple[int, float, float]:
    days = [
        (r["d_received"] - r["d_original"]).days
        for r in po_lines
        if r["supplier"] == supplier and r["d_received"] is not None and r["d_received"] < as_of
    ]
    assert days, "pick a supplier with receipts before as_of"
    return len(days), sum(d > 7 for d in days) / len(days), sum(days) / len(days)


def test_supplier_history_matches_a_hand_computation(ctx: ToolContext, po_lines: list[Row]) -> None:
    events = ctx.data.events()
    as_of = max(e["as_of"] for e in events)
    supplier = events[0]["po_supplier"]
    n, late, mean_days = _hand_history(po_lines, supplier, as_of)
    out = sh.run(ctx, SupplierHistoryInput(supplier=supplier, as_of=as_of))
    assert out.sources == ("po_lines", "delay_events") and out.as_of == as_of
    assert out.n_lines == n and out.late_share == pytest.approx(late)
    assert out.mean_days_late == pytest.approx(mean_days)
    slip = reslip(ctx.data.reslip_history(), supplier, as_of)
    assert out.p80_reslip_days == slip.supplier_p80 and out.n_reslip_events == slip.supplier_n
    assert_no_truth(out)


@pytest.mark.parametrize(
    "days",
    [[0], [1, 2], [1, 2, 4], [-3, 10, 7], [5] * 7, [1, 1, 2] * 333, list(range(-40, 2_000, 7))],
)
def test_supplier_history_mean_is_bit_equal_to_statistics_mean(
    days: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mean is `sum / len` (fast); it must be the very float `statistics.mean` gave."""
    lines = [(date(2025, 1, 1), date(2025, 1, 1) + timedelta(days=d)) for d in days]

    class Data:
        def received_lines(self, _supplier: str, _as_of: date) -> list[tuple[date, date]]:
            return lines

        def reslip_history(self) -> tuple[()]:
            return ()

    ctx = ToolContext(data=Data(), cfg=EngineConfig())  # type: ignore[arg-type]
    out = sh.run(ctx, SupplierHistoryInput(supplier="1", as_of=date(2030, 1, 1)))
    assert out.mean_days_late == float(statistics.mean(days))


def test_supplier_history_is_empty_for_an_unknown_supplier(ctx: ToolContext) -> None:
    out = sh.run(ctx, SupplierHistoryInput(supplier="00000000", as_of=date(2025, 12, 1)))
    assert out.n_lines == 0 and out.late_share is None and out.mean_days_late is None
    assert out.p80_reslip_days is None and out.n_reslip_events == 0


def test_supplier_history_grows_with_as_of(ctx: ToolContext) -> None:
    events = ctx.data.events()
    supplier = events[0]["po_supplier"]
    early = sh.run(ctx, SupplierHistoryInput(supplier=supplier, as_of=events[0]["as_of"]))
    late = sh.run(ctx, SupplierHistoryInput(supplier=supplier, as_of=date(2026, 1, 1)))
    assert early.n_lines <= late.n_lines and early.n_reslip_events <= late.n_reslip_events


# ---------------------------------------------------------------- stock_and_supply
def test_stock_unknown_item_has_no_stock(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "stock_unknown")
    out = stock_and_supply.run(
        ctx, StockAndSupplyInput(item=cases["stock_unknown"]["item"], as_of=event["as_of"])
    )
    assert out.stock is None and out.stock_known is False
    assert out.sources == ("po_lines", "stock_projection") and out.item == event["item"]
    assert_no_truth(out)


def test_stock_covered_item_has_known_stock(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "stock_covered")
    out = stock_and_supply.run(
        ctx,
        StockAndSupplyInput(
            item=cases["stock_covered"]["item"],
            as_of=event["as_of"],
            exclude=_ref(cases["stock_covered"]["po_line"]),
        ),
    )
    # STOCK_MODE=on (default): the engine's reading of the delayed line's warehouse
    assert out.stock_known is True and out.stock is not None and out.stock >= 0
    assert out.stock_note in ("ok", "negative")


def test_stock_and_supply_exclude_and_until(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    item, as_of = cases["two_pos_one_item"]["item"], event["as_of"]
    delayed = _ref(cases["two_pos_one_item"]["po_line"])
    other = _ref(cases["two_pos_one_item"]["other_po_line"])
    full = stock_and_supply.run(ctx, StockAndSupplyInput(item=item, as_of=as_of))
    keys = [s.po_line.key for s in full.supply]
    assert delayed.key in keys and other.key in keys
    assert [s.d_original for s in full.supply] == sorted(s.d_original for s in full.supply)
    assert all(s.open_qty <= s.qty for s in full.supply)

    without = stock_and_supply.run(
        ctx, StockAndSupplyInput(item=item, as_of=as_of, exclude=delayed)
    )
    assert len(without.supply) == len(full.supply) - 1
    assert delayed.key not in [s.po_line.key for s in without.supply]

    first = min(s.d_original for s in full.supply)
    until = stock_and_supply.run(ctx, StockAndSupplyInput(item=item, as_of=as_of, until=first))
    assert until.supply and all(s.d_original <= first for s in until.supply)
    assert len(until.supply) < len(full.supply)
