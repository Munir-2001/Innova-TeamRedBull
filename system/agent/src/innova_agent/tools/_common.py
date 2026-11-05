"""Helpers shared by the tool modules: key mapping, modes, re-slip, arrival parts."""

from dataclasses import replace
from datetime import date

from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ArrivalMode, ArrivalPart, EventRecord, PoLineRef
from steps.s05_stock_and_other_supply.impact import Arrival, Reslip, reslip
from steps.shared.data.base import Row, norm
from steps.shared.engine import schema as rs
from steps.shared.engine.schema import EngineConfig

MODE_TO_ARRIVAL: dict[ArrivalMode, rs.ArrivalMode] = {"announced": "announced", "with_slip": "risk"}
"""Tool mode -> `EngineConfig.arrival`."""

EVENT_RECORD_FIELDS = tuple(
    name for name in EventRecord.model_fields if name not in ("po_line", "as_of")
)


def po_ref(row: Row) -> PoLineRef:
    """The (a, s, n, r) of an event or `po_lines` row as a `PoLineRef`."""
    return PoLineRef(a=str(row["a"]), s=str(row["s"] or ""), n=str(row["n"]), r=str(row["r"]))


def order_code(ref: PoLineRef) -> str:
    """Display code of a PO line: `O` + year + 8-digit number + ` /` + line."""
    n = f"{int(ref.n):08d}" if ref.n.isdigit() else ref.n
    return f"O{ref.a}{n} /{ref.r}"


def open_qty(row: Row) -> float:
    """Ordered quantity minus the receipts known at the row's as_of (already blanked)."""
    return float(row["qty"]) - float(row.get("qty_received") or 0.0)


def same_email(row: Row, email_id: str) -> bool:
    return norm(str(row["email_id"])) == norm(email_id)


def event_record(event: Row) -> EventRecord:
    """An engine event row -> `EventRecord` (truth columns dropped, key folded into po_line)."""
    fields = {name: event.get(name) for name in EVENT_RECORD_FIELDS}
    return EventRecord(as_of=event["as_of"], po_line=po_ref(event), **fields)


def require_event(ctx: ToolContext, event_id: int) -> Row:
    event = ctx.data.event(event_id)
    if event is None:
        raise LookupError(f"event {event_id}: not found")
    return event


def engine_config(ctx: ToolContext, mode: ArrivalMode) -> EngineConfig:
    return replace(ctx.cfg, arrival=MODE_TO_ARRIVAL[mode])


def slip_for(ctx: ToolContext, event: Row, cfg: EngineConfig) -> Reslip | None:
    """The supplier's re-slip known at the event's as_of, in risk mode only (as `reference.run`)."""
    if cfg.arrival != "risk":
        return None
    return reslip(ctx.data.reslip_history(), event["po_supplier"], event["as_of"])


def arrival_parts(arrivals: list[Arrival]) -> tuple[ArrivalPart, ...]:
    return tuple(ArrivalPart(on=on, qty=float(qty)) for on, qty in arrivals)


def days_between(later: date | None, earlier: date | None) -> int | None:
    return (later - earlier).days if later is not None and earlier is not None else None
