"""Builders for hand-made LineFacts / EmailFact used by the pure read-model tests."""

from dataclasses import replace
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from innova_agent.readmodel.domain import EmailFact, LineFacts

ROME = ZoneInfo("Europe/Rome")
ORDER = date(2025, 6, 2)  # Monday
NEED = date(2025, 6, 30)  # Monday
DATA_END = date(2025, 12, 31)


def email(
    email_id: int,
    day: date,
    direction: str = "supplier_to_innova",
    event: str | None = "order_confirmation",
    new_date: date | None = None,
    affects: str | None = "yes",
    *,
    thread: str = "T-1",
    hour: int = 10,
    reason: str | None = None,
    summary: str | None = None,
) -> EmailFact:
    return EmailFact(
        email_id=email_id,
        thread_id=thread,
        sent_at=datetime.combine(day, time(hour), tzinfo=ROME),
        sent_on=day,
        direction=direction,  # type: ignore[arg-type]
        event=event,
        reason_category=reason,
        summary=summary,
        new_delivery_date=new_date,
        affects_delivery=affects,
        link_confidence="high",
    )


def facts(*emails: EmailFact, **overrides: Any) -> LineFacts:
    base = LineFacts(
        a="2025",
        s="1",
        n="6485",
        r="1",
        order_code="O202500006485 /25",
        supplier="19011374",
        supplier_group="1901",
        item="CMP-1000",
        qty=50.0,
        price=10.0,
        warehouse="01",
        closed_flag="C",
        d_order=ORDER,
        d_original=NEED,
        d_due=NEED,
        d_first_receipt=None,
        d_received=None,
        emails=tuple(emails),
    )
    return replace(base, **overrides)
