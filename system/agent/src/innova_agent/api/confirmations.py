"""The Confirmations list (#53): each supplier order confirmation checked against its PO, as the
nightly stored it (`steps/s03_po_line/confirmations_nightly.py`).

`GET /ui/confirmations?as_of&limit` reads `CONFIRMATIONS_STORE` read-only, under the machine
lock (the store's rows carry their synthetic mark). Only what was known at `as_of`: emails sent
on or before it (Rome date, as the delay events), and per email its newest stored reading. The
check's verdict decides the section, nothing is recomputed here:
- `mismatched`: compared, at least one value differs (quantity, price, date, item, a missing or
  extra line, or the PO not found);
- `matched`: compared, nothing differs;
- `to_check`: not compared (the order could not be told, the reading or its values were not
  usable) or nothing could be compared (`not_checked`).
Documents that are not confirmations are counted, not listed. A scoped buyer sees only the
confirmations of the suppliers assigned to them (an order not found has no supplier: hidden).
Without a store the answer is an empty list with `available: false`.
"""

from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field

from innova_agent.api.deps import require_internal_token
from innova_agent.api.events import AsOfDep, ScopeDep
from innova_agent.api.events_schemas import Out
from innova_agent.config import Settings, get_settings
from innova_agent.machine import MachineLockError, ensure_allowed
from steps.s03_po_line.confirmations_nightly import CHECK_VERSION, FIELD_OF_KIND
from steps.s03_po_line.confirmations_store import ConfirmationsStore, result_from_json
from steps.shared.stores.core import MigrationError

router = APIRouter(tags=["confirmations"], dependencies=[Depends(require_internal_token)])

MAX_LIMIT = 2000
Section = Literal["mismatched", "matched", "to_check"]


class Difference(Out):
    field: str = Field(description="quantity | price | date | item | line | po")
    kind: str = Field(description="the check's mismatch kind")
    severity: str
    po_line_no: tuple[int, ...]
    po_value: str
    confirmed_value: str
    delta: str
    days_late: int | None


class ConfirmationRow(Out):
    id: str = Field(description="the stored document: email id and document number")
    sent_date: date
    section: Section
    reason: str | None = Field(description="why it was not compared (to_check)")
    po_number: str | None = Field(description="the order as the check named it")
    supplier: str | None = Field(description="supplier account of the order found")
    verdict: str | None
    severity: str | None
    fields: tuple[str, ...] = Field(description="the fields that differ")
    differences: tuple[Difference, ...]
    n_ok: int | None
    n_unknown: int | None
    notes: tuple[str, ...] = Field(description="what the bridge assumed (codes)")


class SectionCounts(Out):
    mismatched: int
    matched: int
    to_check: int


class ConfirmationsResponse(Out):
    as_of: date
    available: bool = Field(description="false: no confirmations store is configured")
    check_version: str
    counts: SectionCounts
    not_confirmation: int = Field(description="documents that are not confirmations")
    items: tuple[ConfirmationRow, ...] = Field(description="mismatched first, newest first")


def section_of(row: dict[str, Any]) -> Section | None:
    """The list a stored check belongs to; None for a document that is not a confirmation."""
    if row["status"] == "not_confirmation":
        return None
    if row["status"] == "checked" and row["verdict"] == "mismatch":
        return "mismatched"
    if row["status"] == "checked" and row["verdict"] == "matched":
        return "matched"
    return "to_check"


def _differences(raw: str | None) -> tuple[Difference, ...]:
    out = []
    for m in result_from_json(raw).get("mismatches", []):
        out.append(
            Difference(
                field=FIELD_OF_KIND.get(m.get("kind", ""), m.get("kind", "")),
                kind=m.get("kind", ""),
                severity=m.get("severity", ""),
                po_line_no=tuple(int(n) for n in m.get("po_line_no") or ()),
                po_value=m.get("po_value") or "",
                confirmed_value=m.get("confirmed_value") or "",
                delta=m.get("delta") or "",
                days_late=m.get("days_late"),
            )
        )
    return tuple(out)


def _split(value: str | None) -> tuple[str, ...]:
    return tuple(v for v in (value or "").split(",") if v)


def stored_checks(path: Path, as_of: date) -> list[dict[str, Any]]:
    """The newest checks per email known at `as_of`; 503 when the store cannot be opened or this
    machine may not open it (the message names the path and the fix only, never a value)."""
    try:
        with ConfirmationsStore.read_only(path) as store:
            flag = store.synthetic()
            # an empty store holds nothing to protect; otherwise its rows' mark decides
            ensure_allowed(True if flag is None else flag, path, "confirmations store")
            return store.latest_checks(as_of, CHECK_VERSION)
    except MachineLockError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except (OSError, MigrationError, duckdb.Error) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "confirmations store unavailable"
        ) from exc


_ORDER = {"mismatched": 0, "to_check": 1, "matched": 2}


@router.get("/ui/confirmations", response_model=ConfirmationsResponse)
def confirmations(
    as_of: AsOfDep,
    scope: ScopeDep,
    settings: Annotated[Settings, Depends(get_settings)],
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 500,
) -> ConfirmationsResponse:
    counts = {"mismatched": 0, "matched": 0, "to_check": 0}
    if not settings.confirmations_store:
        return ConfirmationsResponse(
            as_of=as_of,
            available=False,
            check_version=CHECK_VERSION,
            counts=SectionCounts(**counts),
            not_confirmation=0,
            items=(),
        )
    rows = stored_checks(Path(settings.confirmations_store).expanduser(), as_of)
    if scope is not None:
        rows = [r for r in rows if r["supplier"] and scope.allows(r["supplier"], None)]
    items: list[ConfirmationRow] = []
    not_confirmation = 0
    for row in rows:
        section = section_of(row)
        if section is None:
            not_confirmation += 1
            continue
        counts[section] += 1
        items.append(
            ConfirmationRow(
                id=f"{row['email_id']}:{row['doc_index']}",
                sent_date=row["sent_date"],
                section=section,
                reason=row["reason"],
                po_number=row["po_number"],
                supplier=row["supplier"],
                verdict=row["verdict"],
                severity=row["severity"],
                fields=_split(row["fields"]),
                differences=_differences(row["result_json"]),
                n_ok=row["n_ok"],
                n_unknown=row["n_unknown"],
                notes=_split(row["notes"]),
            )
        )
    # stable: the store gives newest first; mismatched, then to check, then matched
    items.sort(key=lambda r: _ORDER[r.section])
    return ConfirmationsResponse(
        as_of=as_of,
        available=True,
        check_version=CHECK_VERSION,
        counts=SectionCounts(**counts),
        not_confirmation=not_confirmation,
        items=tuple(items[:limit]),
    )
