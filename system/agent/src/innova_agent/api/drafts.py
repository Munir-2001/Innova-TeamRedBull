"""Supplier draft of a delay event, per language (#12), and the planner's use of it.

- `GET /ui/events/{key}/draft?as_of&mode&lang` runs `draft_supplier_email` through the registry on
  the day's item (its proposal, event and impact), in `it` or `en`. One draft per action
  (`chase`, `ask_partial`, `chase_and_reconfirm_customers`); `accept` and a link-by-hand item get
  a refusal instead. Every number of the draft passed the assistant's numbers check in the tool.
- `POST /ui/events/{key}/draft-use` appends one audit row (`draft_copied` / `draft_opened`):
  who copied or opened which language of which item's draft. The draft text is not stored.

Nothing is ever sent: there is no send endpoint, and the web only copies the text or opens a
`mailto:` link without recipient in the planner's own mail app.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import audit
from innova_agent.api import access
from innova_agent.api import events as events_api
from innova_agent.api.deps import SessionDep, require_internal_token
from innova_agent.api.events import DataDep, RunDep, item_of, require_same_event
from innova_agent.config import Settings, get_settings
from innova_agent.pipeline.calls import dump
from innova_agent.roles import Capability
from innova_agent.sim_mode import active_sim_id
from innova_agent.tools import registry
from innova_agent.tools.context import DECISION_ENTITY, ToolContext
from innova_agent.tools.draft_supplier_email import REFUSE_CONFIDENCE
from innova_agent.tools.models import DraftSupplierEmailOutput, Language, Proposal
from steps.shared.llm.provider import build_provider

router = APIRouter(tags=["drafts"], dependencies=[Depends(require_internal_token)])

DRAFT_TOOL = "draft_supplier_email"
DraftUse = Literal["draft_copied", "draft_opened"]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SupplierDraft(_Out):
    key: str
    event_id: int
    as_of: str
    action: Proposal
    language: Language
    supplier_language: str | None = Field(
        description="the supplier's language (ISO 639-1, `supplier_profile`); null = unknown"
    )
    drafted: bool = Field(description="false: no draft (see refused_reason)")
    refused_reason: str | None
    subject: str
    body: str
    source: Literal["llm", "template", "none"]
    fallback_reason: str | None
    draft_only: Literal[True] = True


class DraftUseRequest(_Out):
    kind: DraftUse
    language: Language
    event_key: str = Field(min_length=1, max_length=200)  # another key on the route now -> 409
    actor: str = Field(min_length=1, max_length=200)


class DraftUseResponse(_Out):
    entry_id: int
    kind: DraftUse


@router.get("/ui/events/{key}/draft", response_model=SupplierDraft)
def event_draft(
    key: str,
    run: RunDep,
    data: DataDep,
    settings: Annotated[Settings, Depends(get_settings)],
    lang: Language = "it",
) -> SupplierDraft:
    item = item_of(run, key)
    with events_api.lock():  # the package's DuckDB connection is not shared between threads
        supplier_language = data.supplier_language(item.event.po_supplier)
    base = {
        "key": item.key,
        "event_id": item.event_id,
        "as_of": run.as_of.isoformat(),
        "action": item.proposal.action,
        "language": lang,
        "supplier_language": supplier_language,
    }
    if item.link_by_hand:  # never a draft without a planner check of the email -> PO link
        return SupplierDraft(
            **base,
            drafted=False,
            refused_reason=REFUSE_CONFIDENCE,
            subject="",
            body="",
            source="none",
            fallback_reason=None,
        )
    payload = {
        "proposal": dump(item.proposal),
        "event": dump(item.event),
        "impact": dump(item.impact),
        "language": lang,
    }
    with events_api.lock():
        ctx = ToolContext(data=data, provider=build_provider(settings))
        out = registry.call(ctx, DRAFT_TOOL, payload)
    if not isinstance(out, DraftSupplierEmailOutput):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "draft refused")
    return SupplierDraft(
        **base,
        drafted=out.drafted,
        refused_reason=out.refused_reason,
        subject=out.subject,
        body=out.body,
        source=out.source,
        fallback_reason=out.fallback_reason,
    )


@router.post(
    "/ui/events/{key}/draft-use",
    response_model=DraftUseResponse,
    dependencies=[Depends(access.require(Capability.ACT_ON_EVENTS))],
)
def event_draft_use(
    key: str,
    body: DraftUseRequest,
    run: RunDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DraftUseResponse:
    """One audit row per copy / open of the draft (append-only; no draft text, nothing sent). In
    simulation mode the row carries `details.sim_id`."""
    item = item_of(run, key)
    require_same_event(item, body.event_key)
    details: dict[str, str] = {
        "key": item.key,
        "event_key": item.event_key,
        "as_of": run.as_of.isoformat(),
        "proposal": item.proposal.action,
        "language": body.language,
    }
    sim_id = active_sim_id(settings)
    if sim_id is not None:
        details["sim_id"] = sim_id
    try:
        entry = audit.record(
            session,
            actor=body.actor,
            action=body.kind,
            entity_type=DECISION_ENTITY,
            entity_id=str(item.event_id),
            details=details,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return DraftUseResponse(entry_id=entry.id, kind=body.kind)
