"""`stock_and_supply`: free stock at `as_of` (None = unknown) and the item's other open PO lines
at their original promise, optionally without the delayed line and only up to `until`."""

from innova_agent.tools._common import open_qty, po_ref
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import StockAndSupplyInput, StockAndSupplyOutput, SupplyLine
from steps.shared.data.base import norm_key

SOURCES = ("po_lines", "stock_projection")


def run(ctx: ToolContext, inp: StockAndSupplyInput) -> StockAndSupplyOutput:
    stock = ctx.data.stock(inp.item, inp.as_of)
    excluded = norm_key(inp.exclude.key) if inp.exclude is not None else None
    supply = [
        SupplyLine(
            po_line=po_ref(row),
            supplier=str(row["supplier"]),
            d_original=row["d_original"],
            qty=float(row["qty"]),
            open_qty=open_qty(row),
        )
        for row in ctx.data.open_po_lines(inp.item, inp.as_of)
        if norm_key(po_ref(row).key) != excluded
        and (inp.until is None or row["d_original"] <= inp.until)
    ]
    return StockAndSupplyOutput(
        as_of=inp.as_of,
        sources=SOURCES,
        item=inp.item,
        stock=stock,
        stock_known=stock is not None,
        supply=tuple(supply),
    )
