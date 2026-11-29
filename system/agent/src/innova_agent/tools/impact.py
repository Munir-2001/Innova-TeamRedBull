"""`impact`: the reference engine's answer for one event (`reference.impact.impact_event`), with
an optional what-if: the announced arrival(s) replaced by one or two given parts. The what-if is
expressed as a modified event row so the engine's own split logic produces exactly those parts;
no engine logic lives here."""

from innova_agent.tools._common import arrival_parts, engine_config, require_event, slip_for
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    ArrivalPart,
    ImpactInput,
    ImpactLink,
    ImpactOutput,
    ImpactSummary,
)
from steps.pipeline.impact_event import impact_event
from steps.s04_new_date.arrival import delayed_arrivals
from steps.s07_customer_orders.margin import NO_TERMS
from steps.shared.data.base import Row
from steps.shared.engine.schema import IMPACT_EVENT_COLUMNS, IMPACT_LINK_COLUMNS

SOURCES = (
    "delay_events",
    "po_lines",
    "production_orders",
    "production_components",
    "customer_lines",
    "prod_to_customer",
    "mrp_pegging",
    "item_master",
    "bom_header",
    "bom_line",
    "time_terms",
)
_DROPPED = ("event_id", "as_of")
LINK_FIELDS = tuple(
    c for c, _ in IMPACT_LINK_COLUMNS if c not in _DROPPED and not c.startswith("t_")
)
SUMMARY_FIELDS = tuple(c for c, _ in IMPACT_EVENT_COLUMNS if c not in _DROPPED)


def what_if_event(event: Row, parts: tuple[ArrivalPart, ...]) -> Row:
    """The event with its announced arrival(s) replaced by `parts` (one or two). `date_kind`
    becomes `arrival`: the parts are arrivals, so no ship days are added."""
    first, last = parts[0], parts[-1]
    out = dict(event)
    out.update(
        new_date=last.on,
        qty_used=sum(p.qty for p in parts),
        date_kind="arrival",
        qty_now=None,
        date_now=None,
        qty_later=None,
        date_later=None,
        split_status="none",
    )
    if len(parts) == 2:
        out.update(
            split_status="split",
            qty_now=first.qty,
            date_now=first.on,
            qty_later=last.qty,
            date_later=last.on,
        )
    return out


def run(ctx: ToolContext, inp: ImpactInput) -> ImpactOutput:
    event = require_event(ctx, inp.event_id)
    cfg = engine_config(ctx, inp.mode)
    slip = slip_for(ctx, event, cfg)
    used = what_if_event(event, inp.arrivals) if inp.arrivals else event
    out_links, out_event = impact_event(
        used,
        ctx.data.links(inp.event_id),
        ctx.data.other_supply(inp.event_id),
        cfg,
        slip,
        ctx.data.margin_terms() if cfg.margin_t2 != "off" else NO_TERMS,
        # the what-if keeps the event's stock: only the delayed line's arrival is replaced
        ctx.data.stock_supply(inp.event_id),
        ctx.data.sibling_supply(inp.event_id),
    )
    return ImpactOutput(
        as_of=event["as_of"],
        sources=SOURCES,
        event_id=inp.event_id,
        mode=inp.mode,
        what_if=inp.arrivals is not None,
        arrivals=arrival_parts(delayed_arrivals(used, cfg, slip)[0]),
        summary=ImpactSummary(**{k: out_event[k] for k in SUMMARY_FIELDS}),
        links=tuple(ImpactLink(**{k: r[k] for k in LINK_FIELDS}) for r in out_links),
    )
