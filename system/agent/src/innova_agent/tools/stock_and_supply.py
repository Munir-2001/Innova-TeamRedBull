"""`stock_and_supply`: free stock at `as_of` (None = unknown) and the item's other open PO lines
at their original promise, optionally without the delayed line and only up to `until`.

With STOCK_MODE=on the stock is the engine's own reading for the delayed line (`exclude`): the
same reader (`s05.stock`), so the tool and the impact never disagree. With the mode off the
engine reads no stock; the tool then shows the package's latest snapshot, as before."""

from innova_agent.tools._common import po_ref
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import StockAndSupplyInput, StockAndSupplyOutput, SupplyLine
from steps.shared.data.base import norm_key, open_qty

SOURCES = ("po_lines", "stock_projection")


def run(ctx: ToolContext, inp: StockAndSupplyInput) -> StockAndSupplyOutput:
    excluded = norm_key(inp.exclude.key) if inp.exclude is not None else None
    reading = ctx.data.stock_reading(inp.item, inp.as_of, excluded)
    stock = reading.usable if reading is not None else ctx.data.stock(inp.item, inp.as_of)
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
        stock_on_hand=reading.on_hand if reading is not None else None,
        stock_overdue_qty=reading.overdue if reading is not None and reading.known else None,
        stock_day=reading.day if reading is not None else None,
        stock_note=reading.note if reading is not None else None,
        stock_overlap_qty=reading.overlap if reading is not None and reading.known else None,
        stock_basis=reading.basis if reading is not None else None,
        supply=tuple(supply),
    )
