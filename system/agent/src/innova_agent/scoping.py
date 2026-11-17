"""Per-planner scoping (setting `PLANNER_SCOPING=on`, default off): a buyer sees only the delay
events and items of the suppliers assigned to them.

The assignment is the admin-managed `planner_assignment` table (`planners.py`): a user's
supplier accounts (`scope_kind = 'supplier'`, 8 digits) and, as the alternative mapping, buyer
codes (`scope_kind = 'buyer_code'`, `item_master.ar_codappr`, the buyer on the item; to confirm
with Innova). An item is in scope when its PO line's supplier is assigned, or its item has an
assigned buyer code. No assignment = nothing in scope.

Only the scoped roles (`roles.SCOPED_ROLES`: buyer, legacy planner) are limited; mrp_controller,
sales and admin see everything. Out of scope is "not found" (404), never "forbidden", so the
existence of another buyer's event does not leak.
"""

from collections import Counter
from dataclasses import dataclass, replace
from typing import Self

from innova_agent.pipeline.models import DailyRun, DayItem, RunSummary, group_counts
from steps.shared.data.base import ChainData, norm


@dataclass(frozen=True)
class Scope:
    """The suppliers and items one scoped user may see."""

    suppliers: frozenset[str]
    buyer_codes: frozenset[str]
    items: frozenset[str]  # the items of `buyer_codes`

    @classmethod
    def of(cls, data: ChainData, suppliers: frozenset[str], buyer_codes: frozenset[str]) -> Self:
        return cls(
            suppliers=frozenset(s for s in (norm(x) for x in suppliers) if s),
            buyer_codes=frozenset(c for c in (norm(x) for x in buyer_codes) if c),
            items=data.items_of_buyer_codes(buyer_codes),
        )

    def allows(self, supplier: str | None, item: str | None) -> bool:
        return (norm(supplier) or "") in self.suppliers or (norm(item) or "") in self.items

    def allows_item(self, item: DayItem) -> bool:
        return self.allows(item.event.po_supplier, item.event.item)


def summary_of(summary: RunSummary, items: list[DayItem]) -> RunSummary:
    """The run's summary recounted on the items in scope (the same counts as the pipeline's
    summary); the risk fields (scoring date, selection) stay the run's."""
    return summary.model_copy(
        update={
            "announced": sum(i.source == "announced" for i in items),
            "predicted": sum(i.source == "predicted" for i in items),
            "link_by_hand": sum(i.link_by_hand for i in items),
            "by_urgency": dict(sorted(Counter(i.urgency for i in items).items())),
            "by_proposal": dict(sorted(Counter(i.proposal.action for i in items).items())),
            "by_group": group_counts(items),
        }
    )


def scoped_run(run: DailyRun, scope: Scope | None) -> DailyRun:
    """The run with only the items in scope (ranking kept) and its summary recounted; the run
    itself when there is no scope."""
    if scope is None:
        return run
    items = tuple(i for i in run.items if scope.allows_item(i))
    return replace(run, items=items, summary=summary_of(run.summary, list(items)))
