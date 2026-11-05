"""`find_po_line`: candidate PO lines for an email (its linked lines) or for an order number (+
item). Lines not yet ordered at `as_of` are skipped; open qty uses the receipts known at as_of."""

from datetime import date

from innova_agent.tools._common import open_qty, po_ref
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import (
    Confidence,
    FindPoLineInput,
    FindPoLineOutput,
    MatchLevel,
    PoLineCandidate,
)
from steps.shared.data.base import Row

SOURCES = ("po_lines", "delay_events")


def _candidate(row: Row, level: MatchLevel, confidence: Confidence) -> PoLineCandidate:
    return PoLineCandidate(
        po_line=po_ref(row),
        order_code=row.get("order_code"),
        supplier=str(row["supplier"]),
        item=str(row["item"]),
        qty=float(row["qty"]),
        open_qty=open_qty(row),
        d_order=row["d_order"],
        d_original=row["d_original"],
        match_level=level,
        match_confidence=confidence,
    )


def _from_email(ctx: ToolContext, email_id: str, as_of: date) -> list[PoLineCandidate]:
    """The PO lines the email's delay events were linked to, ordered by `as_of`, once each."""
    out: list[PoLineCandidate] = []
    seen: set[tuple[str, str, str, str]] = set()
    for row in ctx.data.delay_events(email_id, as_of):
        if row.get("a") is None or row.get("n") is None:
            continue
        key = (str(row["a"]), str(row["s"] or ""), str(row["n"]), str(row["r"]))
        if key in seen:
            continue
        seen.add(key)
        line = ctx.data.po_line(key, as_of)
        if line is not None:
            out.append(_candidate(line, "event_link", row["match_confidence"]))
    return out


def run(ctx: ToolContext, inp: FindPoLineInput) -> FindPoLineOutput:
    if inp.email_id is not None:
        candidates = _from_email(ctx, inp.email_id, inp.as_of)
    else:
        assert inp.order_n is not None  # the input validator guarantees one of the two
        rows = ctx.data.find_po_lines(inp.order_n, inp.item, inp.as_of)
        level: MatchLevel = "order_item_lookup" if inp.item is not None else "order_lookup"
        confidence: Confidence = "medium" if len(rows) == 1 else "low"
        candidates = [_candidate(r, level, confidence) for r in rows]
    return FindPoLineOutput(as_of=inp.as_of, sources=SOURCES, candidates=tuple(candidates))
