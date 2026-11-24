"""Customer deliveries at risk (screen 4, the review's B6): the day's engine impact links grouped
by customer line, for sales (read-only) and the planners.

`GET /ui/customer-impact` reads the same scoped day run as Today (`api/events.py`): every link of
every item that names a customer line, one row per line (a, n, r), with the tightest margin of its
links and the items that reach it. Never the v1 read model (`/customer-deliveries`), which reads
final-value dates. "Late" is the engine's one rule (`steps.s09_proposal.value.late_links`): a hit
link with a negative customer margin. Every computed date and margin is our estimate.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from innova_agent.api import access
from innova_agent.api.deps import require_internal_token
from innova_agent.api.events import RunDep, ScopeDep
from innova_agent.api.events_schemas import Out, ScopeInfo
from innova_agent.pipeline.models import DailyRun, DayItem, Source
from innova_agent.roles import Capability
from innova_agent.tools.models import ArrivalMode, Confidence, ImpactLink, Urgency
from steps.s09_proposal.value import late_links
from steps.shared.display import order_code

router = APIRouter(tags=["customers"], dependencies=[Depends(require_internal_token)])

MAX_LIMIT = 5000
# the weakest link of a line decides how much it can be trusted
CONFIDENCE_RANK: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2}


class CustomerLineItem(Out):
    """One delay item (Today's card) that reaches the customer line."""

    key: str
    event_key: str
    source: Source
    order_code: str = Field(description="the delayed PO line, display only")
    supplier: str = Field(description="supplier account")
    urgency: Urgency
    late: bool = Field(description="this item makes the line late (engine rule)")
    estimated: bool
    link_by_hand: bool


class CustomerLine(Out):
    ca: str | None
    cn: str
    cr: str | None
    customer: str | None = Field(description="customer account")
    customer_due: date | None
    new_completion: date | None = Field(
        description="latest new completion of the production orders feeding it (our estimate)"
    )
    worst_slack: float | None = Field(description="tightest customer margin in days; < 0 = late")
    late: bool
    confidence: Confidence | None = Field(description="the weakest link confidence")
    estimated: bool = Field(description="an item reaching it is predicted or shifted")
    link_by_hand: bool = Field(description="an item reaching it has an email link to check")
    links: int = Field(description="impact links of the day on this line")
    items: tuple[CustomerLineItem, ...] = Field(description="by engine priority")


class CustomerImpactResponse(Out):
    as_of: date
    mode: ArrivalMode
    total: int = Field(description="customer lines reached by the day's items, before `limit`")
    late: int = Field(description="of which late")
    items: tuple[CustomerLine, ...] = Field(description="late first, tightest margin first")
    scope: ScopeInfo | None = None


def _is_late(link: ImpactLink) -> bool:
    return bool(late_links([{"hit": link.hit, "customer_slack": link.customer_slack}]))


def _weakest(a: Confidence | None, b: Confidence | None) -> Confidence | None:
    if a is None or b is None:
        return a or b
    return a if CONFIDENCE_RANK[a] <= CONFIDENCE_RANK[b] else b


def _later(a: date | None, b: date | None) -> date | None:
    if a is None or b is None:
        return a or b
    return max(a, b)


def _tighter(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return b if a is None else a
    return min(a, b)


def _card(item: DayItem, late: bool) -> CustomerLineItem:
    return CustomerLineItem(
        key=item.key,
        event_key=item.event_key,
        source=item.source,
        order_code=order_code(item.event.po_line),
        supplier=item.event.po_supplier,
        urgency=item.proposal.urgency,
        late=late,
        estimated=item.source == "predicted" or item.arrival.estimated,
        link_by_hand=item.link_by_hand,
    )


LineKey = tuple[str | None, str, str | None]


def customer_lines(run: DailyRun) -> list[CustomerLine]:
    """The run's links grouped by customer line, late first, then tightest margin, then due."""
    lines: dict[LineKey, CustomerLine] = {}
    cards: dict[LineKey, dict[str, CustomerLineItem]] = {}
    for item in sorted(run.items, key=lambda i: -i.proposal.priority):
        for link in item.impact.links:
            if link.cn is None:
                continue
            key: LineKey = (link.ca, link.cn, link.cr)
            late = _is_late(link)
            seen = lines.get(key)
            lines[key] = CustomerLine(
                ca=link.ca,
                cn=link.cn,
                cr=link.cr,
                customer=link.customer if seen is None else seen.customer or link.customer,
                customer_due=link.customer_due if seen is None else seen.customer_due,
                new_completion=link.new_completion
                if seen is None
                else _later(seen.new_completion, link.new_completion),
                worst_slack=link.customer_slack
                if seen is None
                else _tighter(seen.worst_slack, link.customer_slack),
                late=late or (seen is not None and seen.late),
                confidence=link.confidence
                if seen is None
                else _weakest(seen.confidence, link.confidence),
                estimated=False,
                link_by_hand=False,
                links=1 if seen is None else seen.links + 1,
                items=(),
            )
            by_key = cards.setdefault(key, {})
            prior = by_key.get(item.key)
            by_key[item.key] = _card(item, late or (prior is not None and prior.late))
    out = []
    for key, line in lines.items():
        items = tuple(cards[key].values())
        out.append(
            line.model_copy(
                update={
                    "items": items,
                    "estimated": any(i.estimated for i in items),
                    "link_by_hand": any(i.link_by_hand for i in items),
                }
            )
        )
    return sorted(
        out,
        key=lambda c: (
            not c.late,
            c.worst_slack if c.worst_slack is not None else float("inf"),
            c.customer_due or date.max,
            c.cn,
        ),
    )


@router.get(
    "/ui/customer-impact",
    response_model=CustomerImpactResponse,
    dependencies=[Depends(access.require(Capability.VIEW_CUSTOMERS))],
)
def customer_impact(
    run: RunDep,
    scope: ScopeDep,
    mode: ArrivalMode = "announced",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 1000,
) -> CustomerImpactResponse:
    lines = customer_lines(run)
    return CustomerImpactResponse(
        as_of=run.as_of,
        mode=mode,
        total=len(lines),
        late=sum(1 for line in lines if line.late),
        items=tuple(lines[:limit]),
        scope=None
        if scope is None
        else ScopeInfo(suppliers=len(scope.suppliers), buyer_codes=len(scope.buyer_codes)),
    )
