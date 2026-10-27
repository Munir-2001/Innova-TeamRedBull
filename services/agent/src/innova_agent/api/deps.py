"""Shared FastAPI dependencies."""

import hmac
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from innova_agent.config import Settings, get_settings
from innova_agent.db import session_scope
from innova_agent.llm.provider import LLMProvider, OllamaProvider


def get_session() -> Iterator[Session]:
    with session_scope() as session:
        yield session


def get_llm(settings: Annotated[Settings, Depends(get_settings)]) -> LLMProvider:
    return OllamaProvider(settings.ollama_url, settings.llm_model, settings.health_probe_timeout_s)


def require_internal_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    expected = settings.internal_api_token.get_secret_value()
    if not expected or not x_internal_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid internal token")
    if not hmac.compare_digest(x_internal_token.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid internal token")


SessionDep = Annotated[Session, Depends(get_session)]
LLMDep = Annotated[LLMProvider, Depends(get_llm)]
