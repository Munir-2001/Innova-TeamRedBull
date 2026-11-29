"""The Email agent (`agents/email.py`) around `draft_supplier_email`: the same draft as the tool
called directly while `AGENT_EMAIL_PROVIDER` is empty (table test, fake provider), the provider
choice, the template fallbacks (agent error, cloud refused), and one `agent_run` audit row per
generated draft with names and counts only, never the draft text. Synthetic package; no LLM, no
network, no real key."""

import json
import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from innova_agent import db
from innova_agent.agents import email as email_agent
from innova_agent.agents.base import MemoryAgentAudit
from innova_agent.agents.email import (
    CLOUD_REFUSED,
    DRAFT_TOOL,
    EmailAgent,
    EmailInput,
    TemplateOnly,
    email_provider,
)
from innova_agent.api import events as events_api
from innova_agent.api.deps import get_session
from innova_agent.api.main import create_app
from innova_agent.config import Settings, get_settings
from innova_agent.models import AuditLog
from innova_agent.pipeline.calls import dump
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import DraftSupplierEmailOutput, Language
from steps.shared.data.contract_data import ContractData
from steps.shared.llm.provider import FakeProvider, OllamaProvider, build_provider
from tests.conftest import TEST_TOKEN
from tests.tools_helpers import make_package

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}
LANGUAGES: tuple[Language, ...] = ("it", "en")


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def data(package_dir: Path) -> Iterator[ContractData]:
    with ContractData(package_dir) as d:
        yield d


@pytest.fixture(scope="module")
def anchor_run(data: ContractData) -> DailyRun:
    return run_daily_triage(data, date.fromisoformat(ANCHOR))


def _input(data: ContractData, item: DayItem, lang: Language) -> EmailInput:
    return EmailInput(
        data=data,
        proposal=dump(item.proposal),
        event=dump(item.event),
        impact=dump(item.impact),
        language=lang,
        event_key=item.event_key,
    )


def _old_path(data: ContractData, item: DayItem, lang: Language) -> Any:
    """`api/drafts.py` before the agent: the tool through the registry, `build_provider`."""
    payload = {
        "proposal": dump(item.proposal),
        "event": dump(item.event),
        "impact": dump(item.impact),
        "language": lang,
    }
    ctx = ToolContext(data=data, provider=build_provider(Settings()))
    return registry.call(ctx, DRAFT_TOOL, payload)


def _no_text(details: dict[str, Any], *texts: str) -> None:
    dumped = json.dumps(details, default=str)
    for text in texts:
        if text:
            assert text not in dumped


# ---------------------------------------------------------------- same output as today
def test_same_draft_as_the_tool_for_every_item_and_language(
    data: ContractData, anchor_run: DailyRun
) -> None:
    """Every announced item of the anchor day, both languages: the agent's output equals the old
    path's (fake provider, `AGENT_EMAIL_PROVIDER` empty), refusals included."""
    items = [i for i in anchor_run.items if i.source == "announced" and not i.link_by_hand]
    assert "accept" in {i.proposal.action for i in items} and len(items) >= 3
    provider = email_provider(Settings())
    assert isinstance(provider, FakeProvider)
    for item in items:
        for lang in LANGUAGES:
            old = _old_path(data, item, lang)
            new = EmailAgent(provider).run(_input(data, item, lang)).output
            assert new == old, (item.key, lang)


@pytest.mark.parametrize(
    ("values", "kind"),
    [
        ({}, FakeProvider),
        ({"llm_provider": "ollama"}, OllamaProvider),
        ({"llm_provider": "ollama", "agent_email_provider": "fake"}, FakeProvider),
        ({"agent_email_provider": "ollama"}, OllamaProvider),
        ({"agent_email_provider": "haiku"}, TemplateOnly),  # no consent -> refused -> template
    ],
)
def test_email_provider(values: dict[str, Any], kind: type) -> None:
    provider = email_provider(Settings.model_validate(values))
    assert isinstance(provider, kind)
    if kind is OllamaProvider and not values.get("agent_email_provider"):
        old = build_provider(Settings.model_validate(values))
        assert isinstance(old, OllamaProvider)
        assert (provider.base_url, provider.model, provider.timeout_s) == (
            old.base_url,
            old.model,
            old.timeout_s,
        )


# ---------------------------------------------------------------- fallbacks and bookkeeping
def _chase(anchor_run: DailyRun) -> DayItem:
    return next(
        i
        for i in anchor_run.items
        if i.source == "announced" and i.proposal.action != "accept" and not i.link_by_hand
    )


def test_result_names_and_counts_only(data: ContractData, anchor_run: DailyRun) -> None:
    item = _chase(anchor_run)
    audit = MemoryAgentAudit()
    result = EmailAgent(FakeProvider(), audit=audit).run(_input(data, item, "it"))
    out = result.output
    assert isinstance(out, DraftSupplierEmailOutput) and out.drafted
    assert (result.agent, result.source, result.tools_called) == (
        "email",
        out.source,
        (DRAFT_TOOL,),
    )
    [(entity, details)] = audit.rows
    assert entity == item.event_key
    assert (details["language"], details["drafted"], details["refused_reason"]) == (
        "it",
        True,
        None,
    )
    assert [t["tool"] for t in details["traces"]] == [DRAFT_TOOL]
    _no_text(details, out.subject, out.body)


def test_a_refusal_is_recorded_with_its_reason(data: ContractData, anchor_run: DailyRun) -> None:
    # since 29 Nov 2026 an `accept` (no impact found) is drafted; a medium link still is not
    item = next(i for i in anchor_run.items if i.source == "announced")
    medium = _input(data, item, "en")
    medium = replace(medium, event={**medium.event, "match_confidence": "medium"})
    audit = MemoryAgentAudit()
    result = EmailAgent(FakeProvider(), audit=audit).run(medium)
    assert result.source == "none"
    details = audit.rows[0][1]
    assert details["drafted"] is False and details["refused_reason"]


def test_an_error_outside_the_tool_falls_back_to_the_template(
    data: ContractData, anchor_run: DailyRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = _chase(anchor_run)
    real = registry.call
    calls = {"n": 0}

    def flaky(ctx: ToolContext, name: str, payload: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyError("bug")
        return real(ctx, name, payload)

    monkeypatch.setattr(email_agent.registry, "call", flaky)
    result = EmailAgent(FakeProvider()).run(_input(data, item, "en"))
    out = result.output
    assert isinstance(out, DraftSupplierEmailOutput) and out.drafted
    assert (out.source, out.fallback_reason) == ("template", "agent_error")
    assert result.fallback_reason == "agent_error"


def test_a_cloud_refusal_gives_the_template(data: ContractData, anchor_run: DailyRun) -> None:
    item = _chase(anchor_run)
    provider = email_provider(Settings.model_validate({"agent_email_provider": "haiku"}))
    result = EmailAgent(provider).run(_input(data, item, "it"))
    out = result.output
    assert isinstance(out, DraftSupplierEmailOutput) and out.drafted
    assert (out.source, out.fallback_reason) == ("template", CLOUD_REFUSED)
    assert (result.provider, result.model, result.cloud) == ("TemplateOnly", "template", False)


# ---------------------------------------------------------------- API: one row per draft
@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    get_settings.cache_clear()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _draft(client: TestClient, key: str, lang: str) -> Any:
    return client.get(
        f"/ui/events/{key}/draft", headers=HEADERS, params={"as_of": ANCHOR, "lang": lang}
    )


@pytest.mark.db
def test_api_writes_one_agent_run_row_per_draft(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = _chase(anchor_run)
    with db.session_scope() as session:
        after = session.scalar(select(func.max(AuditLog.id))) or 0
    bodies = [_draft(client, item.key, lang).json() for lang in LANGUAGES]
    with db.session_scope() as session:
        rows = session.scalars(
            select(AuditLog)
            .where(AuditLog.action == "agent_run", AuditLog.id > after)
            .order_by(AuditLog.id)
        ).all()
    assert [r.entity_id for r in rows] == [item.event_key, item.event_key]
    for row, body, lang in zip(rows, bodies, LANGUAGES, strict=True):
        assert (row.actor, row.entity_type) == ("agent", "event")
        assert row.details["agent"] == "email" and row.details["language"] == lang
        assert row.details["source"] == body["source"] and row.details["drafted"] is True
        _no_text(row.details, body["subject"], body["body"])


class _DownSession:
    def __init__(self) -> None:
        self.rolled_back = False

    def add(self, _row: Any) -> None:
        return None

    def flush(self) -> None:
        raise OperationalError("INSERT", {}, ConnectionRefusedError("down"))

    def rollback(self) -> None:
        self.rolled_back = True


def test_api_draft_when_the_database_is_down(
    client: TestClient,
    anchor_run: DailyRun,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _DownSession()
    client.app.dependency_overrides[get_session] = lambda: session  # type: ignore[attr-defined]
    # create_app swapped the root handlers; alembic's fileConfig may have disabled the logger
    monkeypatch.setattr(logging.getLogger(), "handlers", [caplog.handler])
    monkeypatch.setattr(logging.getLogger("innova_agent.agents.base"), "disabled", False)
    caplog.set_level(logging.WARNING)
    body = _draft(client, _chase(anchor_run).key, "it")
    assert body.status_code == 200 and body.json()["drafted"]
    assert session.rolled_back and "agent run not audited" in caplog.text
    assert body.json()["body"] not in caplog.text
