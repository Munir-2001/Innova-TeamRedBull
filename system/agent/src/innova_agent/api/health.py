"""GET /health — DB, Ollama and last import status."""

import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import __version__, jobs
from innova_agent.api.deps import LLMDep
from innova_agent.db import session_scope

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


class DbHealth(BaseModel):
    ok: bool
    detail: str = ""


class LlmHealth(BaseModel):
    reachable: bool
    model: str
    model_available: bool
    detail: str = ""


class ImportHealth(BaseModel):
    finished_at: datetime | None
    job_id: int | None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    db: DbHealth
    llm: LlmHealth
    last_import: ImportHealth | None


def _probe_db() -> tuple[DbHealth, ImportHealth | None]:
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
            job = jobs.last_succeeded(session, "import")
            last = ImportHealth(finished_at=job.finished_at, job_id=job.id) if job else None
            return DbHealth(ok=True), last
    except SQLAlchemyError as exc:
        log.warning("health: database unreachable", extra={"error": type(exc).__name__})
        return DbHealth(ok=False, detail=type(exc).__name__), None


@router.get("/health", response_model=HealthResponse)
def health(llm: LLMDep) -> HealthResponse:
    db, last_import = _probe_db()
    llm_status = llm.status()
    healthy = db.ok and llm_status.reachable and llm_status.model_available
    return HealthResponse(
        status="ok" if healthy else "degraded",
        version=__version__,
        db=db,
        llm=LlmHealth(**llm_status.__dict__),
        last_import=last_import,
    )
