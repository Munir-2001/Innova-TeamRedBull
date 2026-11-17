"""FastAPI application for the agent service."""

from fastapi import FastAPI

from innova_agent import __version__
from innova_agent.api import admin, assistant, auth, demo, drafts, events, exports, health, sim, ui
from innova_agent.config import get_settings
from innova_agent.logging_setup import configure_logging


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(
        title="Innova Supplier Follow-up — agent API",
        version=__version__,
        description="On-prem API: the day's delay events, their impact, proposals and decisions.",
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
    app.include_router(sim.router)
    return app


app = create_app()
