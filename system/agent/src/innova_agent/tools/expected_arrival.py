"""`expected_arrival`: the delayed line's arrival(s) in the engine's terms: announced date plus
ship days, plus the supplier's p80 re-slip in `with_slip` mode; two parts on a partial split."""

from innova_agent.tools._common import (
    arrival_parts,
    days_between,
    engine_config,
    po_ref,
    require_event,
    slip_for,
)
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ExpectedArrivalInput, ExpectedArrivalOutput
from steps.s04_new_date.arrival import arrival_date, delayed_arrivals

SOURCES = ("delay_events", "po_lines")


def run(ctx: ToolContext, inp: ExpectedArrivalInput) -> ExpectedArrivalOutput:
    event = require_event(ctx, inp.event_id)
    cfg = engine_config(ctx, inp.mode)
    slip = slip_for(ctx, event, cfg)
    delayed, _base = delayed_arrivals(event, cfg, slip)
    shift_days = (arrival_date(event["new_date"], event, cfg, slip) - event["new_date"]).days
    return ExpectedArrivalOutput(
        as_of=event["as_of"],
        sources=SOURCES,
        event_id=inp.event_id,
        mode=inp.mode,
        po_line=po_ref(event),
        d_original=event["d_original"],
        arrivals=arrival_parts(delayed),
        delay_days=days_between(delayed[-1][0], event["d_original"]),
        shift_days=shift_days,
        estimated=shift_days > 0 or event["date_kind"] == "unknown",
    )
