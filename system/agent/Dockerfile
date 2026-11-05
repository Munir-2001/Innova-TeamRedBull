# Built from the repo root (compose: context ../../.., this file), because the pipeline lives in
# /steps next to system/agent. The image keeps the repo layout: /app/system/agent and /app/steps.
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app/system/agent

COPY system/agent/pyproject.toml system/agent/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY system/agent/alembic.ini ./
COPY system/agent/alembic ./alembic
COPY system/agent/src ./src
COPY system/agent/config ./config
COPY steps /app/steps
# Editable install: its .pth puts src/ and the repo root (/app) on the path, so `steps` imports.
RUN uv sync --frozen --no-dev

RUN useradd --system --uid 10001 app
USER app
ENV PATH="/app/system/agent/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "innova_agent.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
