"""`supplier_history`: the supplier's lateness on lines received before `as_of`, and its p80
re-slip over its delay events received before `as_of` (`reference.impact.reslip`)."""

from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import SupplierHistoryInput, SupplierHistoryOutput
from steps.s04_new_date.arrival import reslip

SOURCES = ("po_lines", "delay_events")
LATE_AFTER_DAYS = 7
"""A line is late when received more than this many days after its original promise."""


def run(ctx: ToolContext, inp: SupplierHistoryInput) -> SupplierHistoryOutput:
    days = [
        (received - original).days
        for original, received in ctx.data.received_lines(inp.supplier, inp.as_of)
    ]
    slip = reslip(ctx.data.reslip_history(), inp.supplier, inp.as_of)
    n_lines = len(days)
    return SupplierHistoryOutput(
        as_of=inp.as_of,
        sources=SOURCES,
        supplier=inp.supplier,
        n_lines=n_lines,
        late_share=sum(d > LATE_AFTER_DAYS for d in days) / n_lines if n_lines else None,
        # int sum / int count is correctly rounded, the same float as statistics.mean (whose
        # exact-fraction sum was 15% of a simulated day)
        mean_days_late=sum(days) / n_lines if n_lines else None,
        p80_reslip_days=slip.supplier_p80,
        n_reslip_events=slip.supplier_n,
    )
