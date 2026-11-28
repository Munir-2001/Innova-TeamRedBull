"""The Confirmations list (#53): each supplier order confirmation checked against its PO, as the
nightly stored it (`steps/s03_po_line/confirmations_nightly.py`).

`GET /ui/confirmations?as_of&limit` reads `CONFIRMATIONS_STORE` read-only, under the machine
lock (the store's rows carry their synthetic mark). Only what was known at `as_of`: emails sent
on or before it (Rome date, as the delay events), and per email its newest stored reading. The
check's verdict decides the section, nothing is recomputed here:
- `mismatched`: compared, at least one value differs (quantity, price, date, item, a missing or
  extra line, or the PO not found);
- `matched`: compared, nothing differs and every quantity, price and date was compared;
- `to_check`: not compared (the order could not be told, the reading or its values were not
  usable), nothing differs but a quantity, price or date was not compared (verdict
  `to_check`: not read, or not written in the PDF text), or nothing could be compared
  (`not_checked`).
Documents that are not confirmations are counted, not listed. A scoped buyer sees only the
confirmations of the suppliers assigned to them (an order not found has no supplier: hidden).
Without a store the answer is an empty list with `available: false`.

The suggested reply of one listed document (`GET /ui/confirmations/{id}/reply?as_of&lang`):
the reply plan (`steps/s09_proposal/confirmation_plan.py`: what to ask, from the stored check
and, for a later date, the engine on that PO line as of the email day,
`pipeline/confirmation.py`) and its draft by the Email agent (`agents/reply.py`), in `lang`,
else the supplier's language (Italian when unknown, English for any other). Each draft appends
one `agent_run` audit row (entity `confirmation`; names and counts, never the text). Nothing to
reply (matched, or not compared for a reason the supplier cannot settle) -> the plan and no
draft, no agent run. `POST /ui/confirmations/{id}/reply-use` appends one audit row per copy, open
in the mail program or "mark as sent" (kind and language only). Nothing is ever sent.
"""

from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import audit
from innova_agent.agents.base import AGENT_ACTOR, DbAgentAudit
from innova_agent.agents.email import email_provider
from innova_agent.agents.reply import REPLY_ENTITY, ReplyAgent, ReplyInput
from innova_agent.api import access
from innova_agent.api import events as events_api
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import AsOfDep, DataDep, ScopeDep
from innova_agent.api.events_schemas import Out
from innova_agent.config import Settings, get_settings
from innova_agent.machine import MachineLockError, ensure_allowed
from innova_agent.pipeline.confirmation import date_impacts
from innova_agent.roles import Capability
from innova_agent.scoping import Scope
from innova_agent.sim_mode import active_sim_id
from innova_agent.tools.draft_confirmation_reply import ReplyDraft
from innova_agent.tools.models import Language
from steps.s03_po_line.confirmations_nightly import CHECK_VERSION, FIELD_OF_KIND
from steps.s03_po_line.confirmations_store import ConfirmationsStore, result_from_json
from steps.s09_proposal.confirmation_plan import (
    ConfirmationFacts,
    ReplyPlan,
    build_plan,
    lower_prices_of,
)
from steps.shared.stores.core import MigrationError

router = APIRouter(tags=["confirmations"], dependencies=[Depends(require_internal_token)])

MAX_LIMIT = 2000
Section = Literal["mismatched", "matched", "to_check"]
Row = dict[str, Any]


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


def row_id(row: dict[str, Any]) -> str:
    """The listed document's id: email id and document number."""
    return f"{row['email_id']}:{row['doc_index']}"


def scoped_checks(settings: Settings, as_of: date, scope: Scope | None) -> list[Row]:
    """`stored_checks` of the configured store, cut to the caller's scope (a scoped buyer sees
    only their suppliers; an order not found has no supplier: hidden)."""
    rows = stored_checks(Path(settings.confirmations_store).expanduser(), as_of)
    if scope is not None:
        rows = [r for r in rows if r["supplier"] and scope.allows(r["supplier"], None)]
    return rows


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
    rows = scoped_checks(settings, as_of, scope)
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
                id=row_id(row),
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


# ---- the suggested reply ---------------------------------------------------------------------
ReplyUse = Literal["reply_copied", "reply_opened", "reply_sent"]


class ConfirmationReply(Out):
    id: str
    as_of: date
    sent_date: date
    section: Section
    po_number: str | None
    language: Language
    supplier_language: str | None = Field(
        description="the supplier's language (ISO 639-1, `supplier_profile`); null = unknown"
    )
    plan: ReplyPlan
    draft: ReplyDraft | None = Field(description="null: nothing to reply (see plan)")


class ReplyUseRequest(Out):
    kind: ReplyUse
    language: Language
    actor: str = Field(min_length=1, max_length=200)


class ReplyUseResponse(Out):
    entry_id: int
    kind: ReplyUse


def listed_check(settings: Settings, as_of: date, scope: Scope | None, doc_id: str) -> Row:
    """The listed document `doc_id` as known at `as_of`; 404 when there is no store, no such
    document, it is not a confirmation, or it is out of the caller's scope (never 403: its
    existence does not leak)."""
    if not settings.confirmations_store:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such confirmation")
    for row in scoped_checks(settings, as_of, scope):
        if row_id(row) == doc_id and section_of(row) is not None:
            return row
    raise HTTPException(status.HTTP_404_NOT_FOUND, "no such confirmation")


def facts_of(row: Row, section: Section) -> ConfirmationFacts:
    result = result_from_json(row["result_json"])
    return ConfirmationFacts(
        id=row_id(row),
        section=section,
        reason=row["reason"],
        po_number=row["po_number"],
        mismatches=tuple(result.get("mismatches", [])),
        lower_prices=lower_prices_of(result.get("checks", [])),
    )


def reply_language(lang: Language | None, supplier_language: str | None) -> Language:
    """The asked language, else the supplier's: Italian when unknown, English for any other."""
    if lang is not None:
        return lang
    if supplier_language is None or supplier_language.strip().lower() == "it":
        return "it"
    return "en"


@router.get("/ui/confirmations/{doc_id}/reply", response_model=ConfirmationReply)
def confirmation_reply(
    doc_id: str,
    as_of: AsOfDep,
    data: DataDep,
    scope: ScopeDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    lang: Language | None = None,
) -> ConfirmationReply:
    row = listed_check(settings, as_of, scope, doc_id)
    section = section_of(row)
    assert section is not None  # listed_check keeps confirmations only
    facts = facts_of(row, section)
    with events_api.lock():  # the package's DuckDB connection is not shared between threads
        impacts = date_impacts(data, row, facts.mismatches) if section == "mismatched" else {}
        supplier_language = data.supplier_language(row["supplier"]) if row["supplier"] else None
    plan = build_plan(facts, impacts)
    language = reply_language(lang, supplier_language)
    draft: ReplyDraft | None = None
    if plan.replyable:
        result = ReplyAgent(email_provider(settings)).run(ReplyInput(plan, language))
        DbAgentAudit(
            session, AGENT_ACTOR, active_sim_id(settings), entity_type=REPLY_ENTITY
        ).record_or_log(result, plan.id)
        draft = result.output
    return ConfirmationReply(
        id=plan.id,
        as_of=as_of,
        sent_date=row["sent_date"],
        section=section,
        po_number=row["po_number"],
        language=language,
        supplier_language=supplier_language,
        plan=plan,
        draft=draft,
    )


@router.post(
    "/ui/confirmations/{doc_id}/reply-use",
    response_model=ReplyUseResponse,
    dependencies=[Depends(access.require(Capability.ACT_ON_EVENTS))],
)
def confirmation_reply_use(
    doc_id: str,
    body: ReplyUseRequest,
    as_of: AsOfDep,
    scope: ScopeDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ReplyUseResponse:
    """One append-only audit row per copy, open or "mark as sent" of the reply: the kind, the
    language and the document's fields; no reply text, nothing sent. In simulation mode the row
    carries `details.sim_id`."""
    row = listed_check(settings, as_of, scope, doc_id)
    details: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "section": section_of(row),
        "fields": list(_split(row["fields"])),
        "language": body.language,
        "check_version": CHECK_VERSION,
    }
    sim_id = active_sim_id(settings)
    if sim_id is not None:
        details["sim_id"] = sim_id
    try:
        entry = audit.record(
            session,
            actor=body.actor,
            action=body.kind,
            entity_type=REPLY_ENTITY,
            entity_id=doc_id,
            details=details,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return ReplyUseResponse(entry_id=entry.id, kind=body.kind)
