"""Supplier analysis (Iadi's "Supplier analysis" screen, on the real data): per supplier account,
how it delivered up to the chosen day and what is open now.

`GET /ui/suppliers?as_of&limit` reads `ContractData.supplier_stats` / `supplier_items`: only
what was known at `as_of` (lines ordered by then, receipts by then, emails sent by then, the
week's honest risk scores). On time = received within 7 days of the original promise
(`d_original`), the late rule of the risk model; `d_due` and other final-value dates are never
read. The score is that on-time share in percent, shown only with at least `MIN_RECEIVED`
received lines; the trend compares the last 90 days with the 90 before. The "why" text is built
by code from the same numbers (no LLM). A scoped buyer sees only the suppliers assigned to them.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from innova_agent.api.deps import require_internal_token
from innova_agent.api.events import AsOfDep, DataDep, ScopeDep, lock
from innova_agent.api.events_schemas import Out
from innova_agent.api.items import describe
from innova_agent.api.localize import Localized
from innova_agent.config import Settings, get_settings
from steps.shared.data.base import Row

router = APIRouter(tags=["suppliers"], dependencies=[Depends(require_internal_token)])

MAX_LIMIT = 1000
MIN_RECEIVED = 5  # received lines needed before a score is shown
WINDOW_DAYS = 90


class SupplierItem(Out):
    item: str
    description: str | None
    lines: int
    received: int
    on_time_share: float | None


class SupplierRow(Out):
    supplier: str = Field(description="supplier account")
    score: int | None = Field(description="on-time share of received lines, 0-100; null = few")
    trend: int | None = Field(description="on-time points, last 90 days minus the 90 before")
    lines: int
    open_lines: int
    received: int
    on_time_share: float | None
    mean_days_late: float | None
    at_risk: int = Field(description="open lines the week's risk scores put at p_late >= p_min")
    delay_emails: int
    delay_emails_90d: int
    items: tuple[SupplierItem, ...]
    reason: Localized = Field(description="why this score, worded by code from the numbers")


class SuppliersResponse(Out):
    as_of: date
    total: int = Field(description="suppliers with a PO line ordered by as_of, in scope")
    items: tuple[SupplierRow, ...] = Field(description="most open lines first")


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _trend(row: Row) -> int | None:
    now = _share(row["on_time_window"], row["received_window"])
    before = _share(row["on_time_prev"], row["received_prev"])
    if now is None or before is None or min(row["received_window"], row["received_prev"]) < 3:
        return None
    return round((now - before) * 100)


def reason(row: Row, share: float | None) -> Localized:
    """One line in it/en from the numbers; nothing invented."""
    if share is None or row["received"] < MIN_RECEIVED:
        en = f"Too few received lines to score ({row['received']})."
        it = f"Troppe poche righe ricevute per un punteggio ({row['received']})."
    else:
        pct, n = round(share * 100), row["received"]
        late = row["mean_days_late"] or 0.0
        en = f"On time on {pct}% of {n} received lines (mean {late:.1f} days late)"
        it = f"Puntuale sul {pct}% di {n} righe ricevute (in media {late:.1f} giorni di ritardo)"
    extras_en, extras_it = [], []
    if row["delay_emails_window"]:
        extras_en.append(f"{row['delay_emails_window']} delay emails in 90 days")
        extras_it.append(f"{row['delay_emails_window']} email di ritardo in 90 giorni")
    if row["at_risk"]:
        extras_en.append(f"{row['at_risk']} open lines likely late")
        extras_it.append(f"{row['at_risk']} righe aperte probabilmente in ritardo")
    if extras_en:
        en += "; " + ", ".join(extras_en)
        it += "; " + ", ".join(extras_it)
    return Localized(en=en.rstrip(".") + ".", it=it.rstrip(".") + ".")


@router.get("/ui/suppliers", response_model=SuppliersResponse)
def suppliers(
    data: DataDep,
    as_of: AsOfDep,
    scope: ScopeDep,
    settings: Annotated[Settings, Depends(get_settings)],
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 200,
) -> SuppliersResponse:
    with lock():
        rows = data.supplier_stats(as_of, WINDOW_DAYS, settings.risk_p_min)
        if scope is not None:
            rows = [r for r in rows if r["supplier"] in scope.suppliers]
        shown = rows[:limit]
        items = data.supplier_items(as_of, (r["supplier"] for r in shown))
    codes = [i["item"] for v in items.values() for i in v]
    texts = describe(settings.data_path(), codes)
    out = []
    for row in shown:
        share = _share(row["on_time"], row["received"])
        scored = share is not None and row["received"] >= MIN_RECEIVED
        out.append(
            SupplierRow(
                supplier=row["supplier"],
                score=round(share * 100) if scored and share is not None else None,
                trend=_trend(row),
                lines=row["lines"],
                open_lines=row["open_lines"],
                received=row["received"],
                on_time_share=share,
                mean_days_late=row["mean_days_late"],
                at_risk=row["at_risk"],
                delay_emails=row["delay_emails"],
                delay_emails_90d=row["delay_emails_window"],
                items=tuple(
                    SupplierItem(
                        item=i["item"],
                        description=texts.get(i["item"]),
                        lines=i["lines"],
                        received=i["received"],
                        on_time_share=_share(i["on_time"], i["received"]),
                    )
                    for i in items.get(row["supplier"], [])
                ),
                reason=reason(row, share),
            )
        )
    return SuppliersResponse(as_of=as_of, total=len(rows), items=tuple(out))
