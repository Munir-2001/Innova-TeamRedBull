# Shared (steps 2-9): ChainData: the one read interface of the engine and the tools, with the as_of
#   rules.
# Input -> output: -> protocol, keys, normalisation.
# Called by: every step and tool.
"""`ChainData`: the only way the tools read the chain (docs/reference/agent-plan.md §1, "Data
access").

One method per question, every read restricted to what was known at `as_of`:
- a PO line counts when `d_order <= as_of`; it is open while `d_received` is null or later
- a receipt is known from `d_received` on (as the reference's open-line rule); the re-slip
  history, as the reference, keeps receipts strictly before `as_of`
- stock comes from the latest snapshot taken on or before `as_of`
- events, their demands (`links`) and the other supply are built by the reference engine as of
  each event's email date (`reference.links`), so they are as-of-safe by construction

Rows are plain dicts keyed by the contract column names (`contract/schema.py`,
`reference/schema.py`); dates are `datetime.date`; missing = None. Codes are compared with
`upper(trim())`. Implementations open their source read-only and never write.
`ContractData` (`contract_data.py`) reads the contract package; it is the only adapter
(silver exports the real data in the same package format, docs/reference/agent-plan.md §10, answer
3).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any, Protocol

from steps.s04_new_date.arrival import Arrival, History
from steps.s05_stock_and_other_supply.stock import StockReading
from steps.s07_customer_orders.margin import MarginTerms
from steps.shared.engine.schema import EngineConfig

Row = dict[str, Any]
PoLineKey = tuple[str, str, str, str]  # (a, s, n, r)

HONEST_SET = "tuned_train_only"
"""The `risk_scores` set the app reads by default (`docs/reference/data-contract.md` B6): scored
only on weeks outside the model's training data, so the 2025 replay/demo sees no in-sample
scores."""

TRUTH_COLUMNS = frozenset({"t_po_received", "t_prod_completed", "t_customer_shipped"})
"""Backtest-only columns (`docs/reference/data-contract.md` B4). The engine carries them for the
backtest report; a tool output never holds them."""


def norm(code: str | None) -> str | None:
    """The contract's code comparison: `upper(trim())`."""
    return code.strip().upper() if code is not None else None


def norm_key(key: PoLineKey) -> PoLineKey:
    a, s, n, r = key
    return (norm(a) or "", norm(s) or "", norm(n) or "", norm(r) or "")


class AsOfError(ValueError):
    """A read was asked for data not known at `as_of`."""


class ChainData(Protocol):
    """Read-only, as-of-aware access to one contract package (see the module doc)."""

    @property
    def synthetic(self) -> bool: ...

    @property
    def export_date(self) -> date: ...

    @property
    def config(self) -> EngineConfig:
        """The engine constants the demand tables were built with (horizons, levels)."""
        ...

    @property
    def tables(self) -> tuple[str, ...]:
        """Contract tables present in the package (optional ones may be missing)."""
        ...

    # ---- delay events (email side) ----------------------------------------------------------
    def delay_events(self, email_id: str, as_of: date | None = None) -> list[Row]:
        """The `delay_events` rows of one email (never a body: the contract has none). With
        `as_of`, rows sent after it raise `AsOfError`."""
        ...

    def events(self) -> list[Row]:
        """The reference `events` table (`reference.schema.EVENT_COLUMNS`), by event_id."""
        ...

    def event(self, event_id: int) -> Row | None: ...

    def links(self, event_id: int) -> list[Row]:
        """The event's demands (`reference.schema.LINK_COLUMNS`), as of its email date."""
        ...

    def other_supply(self, event_id: int) -> list[Arrival]:
        """Other open PO lines for the event's item at its email date: (arrival, qty)."""
        ...

    def sibling_supply(self, event_id: int) -> list[Arrival]:
        """The part of `other_supply` from the delayed line's supplier (29 Nov 2026)."""
        ...

    def stock_supply(self, event_id: int) -> StockReading | None:
        """The event's stock reading at its email date (`s05.stock`: the delayed line's
        warehouse, or why it is unknown); None with STOCK_MODE=off, where stock is never read."""
        ...

    def stock_reading(self, item: str, as_of: date, key: PoLineKey | None) -> StockReading | None:
        """The reading the engine gives an event of `item` on the delayed line `key` at `as_of`
        (the same reader, so the tool and the engine never disagree); without a line the
        warehouse is not known and the reading is unknown. None with STOCK_MODE=off."""
        ...

    def stock_readings_for(self, events: list[Row]) -> dict[int, StockReading]:
        """The stock readings of rows given in the `events` shape (the predicted pseudo-events),
        by event id; empty with STOCK_MODE=off."""
        ...

    def reslip_history(self) -> tuple[History, ...]:
        """(po_supplier, new_date, d_received) of every delay event; `reference.impact.reslip`
        keeps the rows received before an `as_of`."""
        ...

    def engine_tables_for(
        self, events: list[Row]
    ) -> tuple[list[Row], dict[int, list[Row]], dict[int, list[Arrival]]]:
        """Run the ported engine's links step on rows given in the `events` shape
        (`reference.schema.EVENT_COLUMNS`), e.g. the pipeline's predicted pseudo-events: the
        events as the engine shaped them, their demands and their other supply, by event id.
        The tables of the package's own events are not changed."""
        ...

    # ---- PO lines (supply side) --------------------------------------------------------------
    def po_line(self, key: PoLineKey, as_of: date) -> Row | None:
        """One `po_lines` row, if ordered by `as_of`; receipt fields are blanked when the receipt
        is not known yet (`d_received > as_of`)."""
        ...

    def open_po_lines(self, item: str, as_of: date) -> list[Row]:
        """`po_lines` for the item ordered by `as_of` and still open at it, by `d_original`."""
        ...

    def find_po_lines(self, order_n: str, item: str | None, as_of: date) -> list[Row]:
        """`po_lines` whose order number is `order_n` (and item, when given), ordered by
        `as_of`."""
        ...

    def received_lines(self, supplier: str, as_of: date) -> list[tuple[date, date]]:
        """(d_original, d_received) of the supplier's lines received before `as_of`."""
        ...

    # ---- stock and risk ----------------------------------------------------------------------
    def stock(self, item: str, as_of: date) -> float | None:
        """Free stock on `as_of` from the latest snapshot on or before it; None = unknown (no
        table, no snapshot, or the item is not in it)."""
        ...

    def risk_scores(self, as_of: date, scored_by: str = HONEST_SET) -> list[Row]:
        """`risk_scores` rows of the set `scored_by` (default: the honest set) at the latest
        scoring date on or before `as_of` within that set; empty when the table is absent or
        the set has no scoring date yet (`docs/reference/data-contract.md` B6)."""
        ...

    # ---- reference data (as-of agnostic) -----------------------------------------------------
    def supplier_language(self, supplier: str) -> str | None:
        """The supplier's language (ISO 639-1, `supplier_profile`); None = unknown (no table or
        no row). Reference data: not dated, the same on every as_of."""
        ...

    def margin_terms(self) -> MarginTerms:
        """Product family of each item (`item_master.ar_famprod`) and the T2 term of each family
        (`time_terms`), for the post-parity margin (`reference.margin`). Reference data: not
        dated; empty when the table is absent."""
        ...

    def email_body(self, email_id: str) -> str | None:
        """The email's text (`email_bodies`, optional, on-prem / demo only); None when absent.
        Never logged, never exported: only the event detail shows it, behind SHOW_EMAIL_TEXT."""
        ...

    def email_ids_of_message(self, message_key: str) -> tuple[str, ...]:
        """The package's email ids whose message key (`email_ids`, optional, contract B17) is
        `message_key`, sorted; empty when the table is absent. Reference data: not dated."""
        ...

    def items_of_buyer_codes(self, codes: frozenset[str]) -> frozenset[str]:
        """Items whose buyer code (`item_master.ar_codappr`) is in `codes` (planner scoping by
        buyer code). Reference data: not dated."""
        ...

    def buyer_codes(self) -> tuple[str, ...]:
        """Every buyer code of `item_master.ar_codappr`, sorted (the admin's assignment list)."""
        ...

    def supplier_accounts(self) -> tuple[str, ...]:
        """Every supplier account of `po_lines`, sorted (the admin's assignment list)."""
        ...

    def close(self) -> None: ...


@contextmanager
def opened(data: ChainData) -> Iterator[ChainData]:
    try:
        yield data
    finally:
        data.close()


def open_qty(row: Row) -> float:
    """Ordered quantity minus the receipts known at the row's as_of (already blanked)."""
    return float(row["qty"]) - float(row.get("qty_received") or 0.0)
