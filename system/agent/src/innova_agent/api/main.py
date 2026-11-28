"""FastAPI application for the agent service."""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from innova_agent import __version__
from innova_agent.api import (
    admin,
    arrivals,
    assistant,
    auth,
    confirmations,
    connections,
    customers,
    day_decisions,
    demo,
    drafts,
    events,
    exports,
    health,
    sim,
    suppliers,
    ui,
)
from innova_agent.config import get_settings
from innova_agent.logging_setup import configure_logging

log = logging.getLogger(__name__)


def _warm_up() -> None:
    try:
        events.warm_up(get_settings())
    except Exception as exc:  # noqa: BLE001  the first request runs the same code and answers
        # the error itself; the log keeps the type only (an engine message may name a value)
        log.warning("warm-up failed: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Warm the events caches in the background: the API answers /health at once."""
    threading.Thread(target=_warm_up, name="events-warm-up", daemon=True).start()
    yield


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(
        title="Innova Supplier Follow-up — agent API",
        version=__version__,
        description="On-prem API: the day's delay events, their impact, proposals and decisions.",
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(ui.router)
    app.include_router(events.router)
    app.include_router(demo.router)
    app.include_router(assistant.router)
    app.include_router(drafts.router)
    app.include_router(exports.router)
    app.include_router(admin.router)
    app.include_router(connections.router)
    app.include_router(sim.router)
    app.include_router(customers.router)
    app.include_router(suppliers.router)
    app.include_router(day_decisions.router)
    app.include_router(confirmations.router)
    app.include_router(arrivals.router)
    return app


app = create_app()
