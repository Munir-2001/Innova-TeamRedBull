# Step 9 · Proposal: what a confirmed date later than the PO means: the engine on that PO line
#   arriving on the confirmed date, as of the email day.
# Input -> output: ChainData + one stored confirmation check -> DateImpact per late PO line.
# Called by: the API (/ui/confirmations/{id}/reply).
"""The engine behind the confirmation reply (`steps/s09_proposal/confirmation_plan.py`).

Each PO line of a `date` difference becomes a pseudo-event the way a predicted line does
(`predicted.line_event`, `WithPseudoEvents`): the line, still open on the email day, arrives on
the confirmed date (already an arrival date: the bridge added the ship days). It goes through
the same tools in the same order as every item of the day (`pipeline.chain.run_chain`), with
the package's engine settings (stock honoured per `STOCK_MODE`), in `announced` mode, as of the
email day: no hindsight. Nothing is written; the step-9 delay draft is not made (the reply is
drafted from the plan).

A line is skipped (the plan then says the impact is unknown) when the check's order key is
missing, the line is not found as of the email day, is received or has nothing open, has no
original date, or the confirmed date is not later than its own original date.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from innova_agent.pipeline.chain import ChainRequest, run_chain
from innova_agent.tools.context import ToolContext
from steps.s03_po_line.confirmation_check import parse_date
from steps.s03_po_line.confirmations_nightly import CONFIRMATION_EVENT
from steps.s08_supplier_score.predicted import line_event
from steps.s09_proposal.confirmation_plan import DateImpact
from steps.s09_proposal.draft import requested_date
from steps.shared.data.base import ChainData, Row, norm, open_qty
from steps.shared.data.pseudo_data import WithPseudoEvents
from steps.shared.llm.provider import FakeProvider

CONFIRMATION_EVENT_ID_BASE = 2_000_000
"""Confirmation pseudo-events get ids from here (predicted lines start at 1,000,000)."""
CONFIRMATION_EMAIL_PREFIX = "confirmation:"


def _line_no(r: object) -> int | None:
    text = str(r).strip()
    return int(text) if text.isdigit() else None


def po_line_of(data: ChainData, check: Mapping[str, Any], line_no: int, day: date) -> Row | None:
    """The PO line `line_no` of the check's order (a, s, n) as known on `day`."""
    a, s, n = check.get("po_a"), check.get("po_s"), check.get("po_n")
    if a is None or n is None:
        return None
    for line in data.find_po_lines(str(n), None, day):
        same = norm(str(line["a"])) == norm(str(a)) and norm(str(line["s"] or "")) == norm(
            str(s or "")
        )
        if same and _line_no(line["r"]) == line_no:
            return line
    return None


def late_lines(
    data: ChainData, check: Mapping[str, Any], mismatches: Sequence[Mapping[str, Any]]
) -> list[tuple[int, Row, date]]:
    """(line no, open PO line, confirmed date) of every line the engine can run on."""
    day: date = check["sent_date"]
    out: list[tuple[int, Row, date]] = []
    seen: set[int] = set()
    for m in mismatches:
        if m.get("kind") != "date":
            continue
        confirmed = parse_date(m.get("confirmed_value"))
        for raw in m.get("po_line_no") or ():
            no = int(raw)
            if no in seen or confirmed is None:
                continue
            line = po_line_of(data, check, no, day)
            if (
                line is None
                or line.get("received")
                or open_qty(line) <= 0
                or line.get("d_original") is None
                or confirmed <= line["d_original"]
            ):
                continue
            seen.add(no)
            out.append((no, line, confirmed))
    return out


def date_impacts(
    data: ChainData, check: Mapping[str, Any], mismatches: Sequence[Mapping[str, Any]]
) -> dict[int, DateImpact]:
    """The engine's answer per late PO line of one stored check (see the module doc). The
    caller holds the package lock."""
    lines = late_lines(data, check, mismatches)
    if not lines:
        return {}
    email_id = f"{CONFIRMATION_EMAIL_PREFIX}{check['email_id']}:{check['doc_index']}"
    events = [
        line_event(
            line,
            check["sent_date"],
            confirmed,
            event_id=CONFIRMATION_EVENT_ID_BASE + i,
            email_id=email_id,
            line_no=no,
            event_type=CONFIRMATION_EVENT,
        )
        for i, (no, line, confirmed) in enumerate(lines, start=1)
    ]
    ctx = ToolContext(data=WithPseudoEvents.build(data, events), provider=FakeProvider())
    out: dict[int, DateImpact] = {}
    for event in events:
        # link confidence "medium": run_chain then skips the step-9 delay draft, which the
        # reply does not use; the impact and the proposal do not depend on it
        item = run_chain(
            ctx,
            ChainRequest(
                event_id=int(event["event_id"]),
                source="announced",
                link_confidence="medium",
                mode="announced",
                language="it",
            ),
        )
        summary = item.impact.summary
        out[int(event["line_no"])] = DateImpact(
            line_no=int(event["line_no"]),
            action=item.proposal.action,
            urgency=item.proposal.urgency,
            prod_orders_hit=summary.prod_orders_hit,
            customer_lines_hit=summary.customer_lines_hit,
            worst_slack=summary.worst_slack,
            partial_qty=item.proposal.partial_qty,
            partial_by=item.proposal.partial_by,
            latest_by=requested_date(item.event, item.impact),
        )
    return out
