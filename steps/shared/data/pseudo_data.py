# Step 8 · Supplier score: a ChainData that also knows the day's predicted pseudo-events.
# Input -> output: ChainData + pseudo-events -> ChainData.
# Called by: innova_agent/pipeline/run.py, the assistant context, the perf tests.
"""`WithPseudoEvents`: a `ChainData` that also knows the day's predicted pseudo-events.

The tools read events, demands and other supply by event id; this wrapper answers those reads
for the pseudo ids (>= `PREDICTED_EVENT_ID_BASE`) from the tables the ported engine built for
them (`ChainData.engine_tables_for`) and delegates everything else to the wrapped data. A
`risk:` email id has no delay_events rows. The wrapped data is owned by the caller: `close()`
does nothing."""

from datetime import date

from steps.s04_new_date.arrival import Arrival, History
from steps.s05_stock_and_other_supply.stock import StockReading
from steps.s07_customer_orders.margin import MarginTerms
from steps.shared.data.base import HONEST_SET, ChainData, PoLineKey, Row
from steps.shared.engine.schema import EngineConfig

PSEUDO_EMAIL_PREFIX = "risk:"


class WithPseudoEvents:
    def __init__(
        self,
        data: ChainData,
        events: list[Row],
        links: dict[int, list[Row]],
        other: dict[int, list[Arrival]],
    ) -> None:
        self._data = data
        self._events = {int(e["event_id"]): dict(e) for e in events}
        self._links = {int(k): [dict(r) for r in v] for k, v in links.items()}
        self._other = {int(k): list(v) for k, v in other.items()}
        # a predicted line gets stock like an announced one (empty with STOCK_MODE=off)
        self._stock = data.stock_readings_for(list(self._events.values()))

    @classmethod
    def build(cls, data: ChainData, events: list[Row]) -> "WithPseudoEvents":
        shaped, links, other = data.engine_tables_for(events)
        return cls(data, shaped, links, other)

    # ---- package facts ------------------------------------------------------------------------
    @property
    def synthetic(self) -> bool:
        return self._data.synthetic

    @property
    def export_date(self) -> date:
        return self._data.export_date

    @property
    def config(self) -> EngineConfig:
        return self._data.config

    @property
    def tables(self) -> tuple[str, ...]:
        return self._data.tables

    # ---- events: the pseudo ones here, the rest delegated -----------------------------------
    def delay_events(self, email_id: str, as_of: date | None = None) -> list[Row]:
        if email_id.strip().lower().startswith(PSEUDO_EMAIL_PREFIX):
            return []
        return self._data.delay_events(email_id, as_of)

    def events(self) -> list[Row]:
        pseudo = [dict(e) for _, e in sorted(self._events.items())]
        return self._data.events() + pseudo

    def event(self, event_id: int) -> Row | None:
        if int(event_id) in self._events:
            return dict(self._events[int(event_id)])
        return self._data.event(event_id)

    def links(self, event_id: int) -> list[Row]:
        if int(event_id) in self._events:
            return [dict(r) for r in self._links.get(int(event_id), [])]
        return self._data.links(event_id)

    def other_supply(self, event_id: int) -> list[Arrival]:
        if int(event_id) in self._events:
            return list(self._other.get(int(event_id), []))
        return self._data.other_supply(event_id)

    def sibling_supply(self, event_id: int) -> list[Arrival]:
        # a pseudo event (predicted line) has no announcing supplier: no sibling supply
        if int(event_id) in self._events:
            return []
        return self._data.sibling_supply(event_id)

    def stock_supply(self, event_id: int) -> StockReading | None:
        if int(event_id) in self._events:
            return self._stock.get(int(event_id))
        return self._data.stock_supply(event_id)

    def stock_reading(self, item: str, as_of: date, key: PoLineKey | None) -> StockReading | None:
        return self._data.stock_reading(item, as_of, key)

    def stock_readings_for(self, events: list[Row]) -> dict[int, StockReading]:
        return self._data.stock_readings_for(events)

    def reslip_history(self) -> tuple[History, ...]:
        return self._data.reslip_history()

    def engine_tables_for(
        self, events: list[Row]
    ) -> tuple[list[Row], dict[int, list[Row]], dict[int, list[Arrival]]]:
        return self._data.engine_tables_for(events)

    # ---- everything else: delegated --------------------------------------------------------
    def po_line(self, key: PoLineKey, as_of: date) -> Row | None:
        return self._data.po_line(key, as_of)

    def open_po_lines(self, item: str, as_of: date) -> list[Row]:
        return self._data.open_po_lines(item, as_of)

    def find_po_lines(self, order_n: str, item: str | None, as_of: date) -> list[Row]:
        return self._data.find_po_lines(order_n, item, as_of)

    def received_lines(self, supplier: str, as_of: date) -> list[tuple[date, date]]:
        return self._data.received_lines(supplier, as_of)

    def stock(self, item: str, as_of: date) -> float | None:
        return self._data.stock(item, as_of)

    def risk_scores(self, as_of: date, scored_by: str = HONEST_SET) -> list[Row]:
        return self._data.risk_scores(as_of, scored_by)

    def supplier_language(self, supplier: str) -> str | None:
        return self._data.supplier_language(supplier)

    def margin_terms(self) -> MarginTerms:
        return self._data.margin_terms()

    def email_body(self, email_id: str) -> str | None:
        return self._data.email_body(email_id)

    def email_ids_of_message(self, message_key: str) -> tuple[str, ...]:
        return self._data.email_ids_of_message(message_key)

    def items_of_buyer_codes(self, codes: frozenset[str]) -> frozenset[str]:
        return self._data.items_of_buyer_codes(codes)

    def supplier_accounts(self) -> tuple[str, ...]:
        return self._data.supplier_accounts()

    def buyer_codes(self) -> tuple[str, ...]:
        return self._data.buyer_codes()

    def close(self) -> None:
        """The wrapped data belongs to the caller."""
