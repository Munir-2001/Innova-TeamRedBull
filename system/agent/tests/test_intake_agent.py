"""`IntakeAgent` around the confirmation reader, with fake extractors and a stub Messages client
only: no LLM, no network, no real key. All values of the readings are invented; the audit row
must carry counts and names only, and a hash as its entity."""

import json
import re
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from innova_agent import db
from innova_agent.agents.base import AGENT_ACTOR, DbAgentAudit, MemoryAgentAudit
from innova_agent.agents.intake import (
    CONFIRMATION_ENTITY,
    IntakeAgent,
    IntakeInput,
    confirmation_entity_id,
)
from innova_agent.config import Settings
from innova_agent.machine import cloud_clearance
from innova_agent.models import AuditLog
from steps.confirmations.prompt import PROMPT_VERSION
from steps.shared.llm.haiku import HAIKU_MODEL, TOOL_NAME, HaikuError, HaikuProvider
from steps.shared.llm.provider import FakePdfExtractor

EMAIL_DATE = date(2025, 11, 20)
FAKE_KEY = "sk-test-not-a-real-key-321"
CONSENT = "NDA-test"
PDF_A, PDF_B = ("conferma_fornitore.pdf", b"%PDF-1.4 a"), ("second.pdf", b"%PDF-1.4 b")
# every value of the invented reading: none may reach the audit row
VALUES = ("7342", "Vs. ordine", "CF-6620", "ZT-4410", "ZT-4411", "09/12/2025", "EVIDENCE-ROW-55")
READING: dict[str, Any] = {
    "documents": [
        {
            "doc_type": "order_confirmation",
            "supplier_doc_number": "CF-6620",
            "innova_order_refs": [{"text": "7342", "label": "Vs. ordine"}],
            "lines": [
                {
                    "supplier_item": "ZT-4410",
                    "quantity_text": "12",
                    "date_text": "09/12/2025",
                    "evidence": "EVIDENCE-ROW-55",
                },
                {"supplier_item": "ZT-4411", "quantity_text": "5"},
            ],
        }
    ]
}


def _input(*pdfs: tuple[str, bytes]) -> IntakeInput:
    return IntakeInput(list(pdfs), EMAIL_DATE, 30.0)


class _Raising:
    model = "raising"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def extract_json_pdfs(self, *args: Any) -> str:
        raise self.exc


def _haiku(answer: dict[str, Any]) -> HaikuProvider:
    """The cloud provider on a stub client that answers with the forced tool."""
    usage = SimpleNamespace(input_tokens=900, output_tokens=70)
    block = {"type": "tool_use", "id": "t1", "name": TOOL_NAME, "input": answer}
    reply = SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **params: reply))
    settings = Settings.model_validate(
        {
            "cloud_llm_consent": CONSENT,
            "cloud_llm_agents": "intake",
            "anthropic_api_key": FAKE_KEY,
        }
    )
    clearance = cloud_clearance("intake", settings)
    return HaikuProvider(SecretStr(FAKE_KEY), HAIKU_MODEL, clearance, client=client)


def test_one_audit_row_per_reading() -> None:
    audit = MemoryAgentAudit()
    agent = IntakeAgent(_haiku(READING), audit)
    first = agent.run(_input(PDF_A, PDF_B))
    agent.run(_input(PDF_A, PDF_B))
    assert first.output.status == "ok" and len(first.output.documents[0].lines) == 2
    assert len(audit.rows) == 2
    entity_id, details = audit.rows[0]
    assert details == {
        "agent": "intake",
        "provider": "HaikuProvider",
        "model": HAIKU_MODEL,
        "cloud": True,
        "consent": CONSENT,
        "source": "llm",
        "fallback_reason": None,
        "tools_called": [],
        "calls": 1,
        "input_tokens": 900,
        "output_tokens": 70,
        "duration_ms": details["duration_ms"],
        "traces": [],
        "mode": "confirmation",
        "prompt_version": PROMPT_VERSION,
        "n_pdfs": 2,
        "status": "ok",
        "n_documents": 1,
        "n_lines": 2,
    }
    row = json.dumps(audit.rows)
    for value in (*VALUES, PDF_A[0], PDF_B[0], FAKE_KEY):
        assert value not in row


@pytest.mark.parametrize(
    ("extractor", "source", "reason"),
    [
        (FakePdfExtractor(json.dumps(READING)), "fake", None),
        (FakePdfExtractor("not json"), "none", "invalid_json"),
        (_Raising(HaikuError("refusal")), "none", "extractor_error"),
        (_Raising(KeyError("SECRET-DETAIL")), "none", "extractor_error"),  # the agent's fallback
    ],
)
def test_extractor_error_is_recorded(extractor: Any, source: str, reason: str | None) -> None:
    """Only the cloud provider counts as `llm`; a reading that failed has no source."""
    audit = MemoryAgentAudit()
    result = IntakeAgent(extractor, audit).run(_input(PDF_A))
    [(_, details)] = audit.rows
    assert (details["source"], details["fallback_reason"]) == (source, reason)
    assert (details["cloud"], details["consent"]) == (False, None)
    assert details["status"] == result.output.status
    assert "SECRET-DETAIL" not in json.dumps(details) + result.output.model_dump_json()


def test_no_pdf_is_recorded_without_a_call() -> None:
    audit = MemoryAgentAudit()
    result = IntakeAgent(_Raising(AssertionError("called")), audit).run(_input())
    [(_, details)] = audit.rows
    assert result.output.status == "no_pdf"
    assert (details["source"], details["fallback_reason"], details["n_pdfs"]) == (
        "none",
        "no_pdf",
        0,
    )


def test_entity_is_a_hash() -> None:
    audit = MemoryAgentAudit()
    agent = IntakeAgent(FakePdfExtractor(json.dumps(READING)), audit)
    for pdfs in ((PDF_A, PDF_B), (PDF_A, PDF_B), (PDF_B, PDF_A), (PDF_A,)):
        agent.run(_input(*pdfs))
    same, again, swapped, one = (entity_id for entity_id, _ in audit.rows)
    assert re.fullmatch(r"[0-9a-f]{32}", same)
    assert same == again and len({same, swapped, one}) == 3
    # the file name is no part of it: the same bytes under another name give the same entity
    assert confirmation_entity_id([("renamed.pdf", PDF_A[1])]) == one


def test_db_row_is_a_confirmation(migrated_db: str) -> None:
    pdfs = (("a.pdf", b"%PDF-1.4 db row"),)
    entity_id = confirmation_entity_id(pdfs)
    with db.session_scope() as session:
        after = max(session.scalars(select(AuditLog.id)).all(), default=0)
        sink = DbAgentAudit(session, actor=AGENT_ACTOR, entity_type=CONFIRMATION_ENTITY)
        IntakeAgent(FakePdfExtractor(json.dumps(READING)), sink).run(_input(*pdfs))
    with db.session_scope() as session:
        [row] = session.scalars(
            select(AuditLog).where(AuditLog.entity_id == entity_id, AuditLog.id > after)
        ).all()
    assert (row.actor, row.action, row.entity_type) == ("agent", "agent_run", "confirmation")
    assert row.details["mode"] == "confirmation" and row.details["n_lines"] == 2
    for value in VALUES:
        assert value not in json.dumps(row.details)
