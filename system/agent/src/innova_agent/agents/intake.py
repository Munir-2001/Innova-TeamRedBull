"""`IntakeAgent`: the order-confirmation reader (`steps/confirmations/read.read_confirmation`)
as an agent.

The reader keeps everything it does: the prompt, the one extractor call, the validation and the
normalisation; a wrong answer is a status, never an error. The agent adds one `AgentResult` of
names and counts (`mode: confirmation`, prompt version, PDFs sent, status, documents and lines
read; never a value of the reading) for the audit hook. The audit entity is a hash of the PDFs
sent, never a file name.
"""

import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from innova_agent.agents.base import AgentAudit, AgentSpec, BaseAgent, Clock, Source
from steps.confirmations.read import ConfirmationReading, read_confirmation
from steps.shared.llm.haiku import HaikuProvider
from steps.shared.llm.provider import PdfJsonExtractor

CONFIRMATION_MODE = "confirmation"
CONFIRMATION_ENTITY = "confirmation"  # `audit_log.entity_type` of a confirmation reading


def intake_spec() -> AgentSpec:
    """No model-chosen tools: the code makes the one extractor call."""
    return AgentSpec(name="intake")


def confirmation_entity_id(pdfs: Sequence[tuple[str, bytes]]) -> str:
    """First 32 hex of the sha256 over the sha256 digests of the PDFs, in order: the same PDFs
    in the same order give the same id, and no file name is part of it."""
    outer = hashlib.sha256()
    for _, data in pdfs:
        outer.update(hashlib.sha256(data).digest())
    return outer.hexdigest()[:32]


@dataclass(frozen=True)
class IntakeInput:
    """One reading: the PDFs sent (file name, bytes), in sent order, and the email date."""

    pdfs: Sequence[tuple[str, bytes]]
    email_date: date
    timeout_s: float


class IntakeAgent(BaseAgent[IntakeInput, ConfirmationReading]):
    """Output: the reader's `ConfirmationReading`; an error that escapes the reader ends in an
    `extractor_error` reading."""

    def __init__(
        self,
        provider: PdfJsonExtractor,
        audit: AgentAudit | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        super().__init__(intake_spec(), provider, audit, clock)
        self.extractor = provider

    def _run(self, inp: IntakeInput) -> ConfirmationReading:
        return read_confirmation(inp.pdfs, inp.email_date, self.extractor, inp.timeout_s)

    def _fallback(self, inp: IntakeInput, reason: str) -> ConfirmationReading:
        return ConfirmationReading(
            status="extractor_error",
            error_type=reason,
            model=self.extractor.model,
            n_pdfs=len(inp.pdfs),
        )

    def _describe(self, out: ConfirmationReading) -> tuple[Source, str | None, tuple[str, ...]]:
        if out.status != "ok":
            return "none", out.status, ()
        return ("llm" if isinstance(self.provider, HaikuProvider) else "fake"), None, ()

    def _details(self, inp: IntakeInput, out: ConfirmationReading) -> dict[str, Any]:
        return {
            "mode": CONFIRMATION_MODE,
            "prompt_version": out.prompt_version,
            "n_pdfs": out.n_pdfs,
            "status": out.status,
            "n_documents": len(out.documents),
            "n_lines": sum(len(doc.lines) for doc in out.documents),
        }

    def entity_id(self, inp: IntakeInput) -> str:
        return confirmation_entity_id(inp.pdfs)
