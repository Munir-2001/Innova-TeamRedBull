"""draft_supplier_email (refusals, template facts, provider paths), log_decision (memory and
audit log) and the registry (names, schemas, traces, error records)."""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, get_args

import pytest
from sqlalchemy import select

from innova_agent.db import session_scope
from innova_agent.models import AuditLog
from innova_agent.tools import draft_supplier_email as draft
from innova_agent.tools import impact, log_decision, propose_action, read_email, registry
from innova_agent.tools.context import (
    DECISION_ACTION,
    AuditDecisionLog,
    MemoryDecisionLog,
    ToolContext,
)
from innova_agent.tools.models import (
    DraftSupplierEmailInput,
    EventRecord,
    ImpactInput,
    Language,
    LogDecisionInput,
    LogDecisionOutput,
    Proposal,
    ProposeActionInput,
    ProposeActionOutput,
    ReadEmailInput,
    ReadEmailOutput,
    ToolErrorOutput,
)
from steps.s09_proposal import draft as step_draft
from steps.shared.display import order_code
from steps.shared.engine.schema import PROPOSALS
from steps.shared.llm.provider import FakeProvider, ProviderStatus
from tests.tools_helpers import (
    Row,
    assert_no_truth,
    event_of_case,
    load_cases,
    make_ctx,
    make_package,
)

HEX64 = re.compile(r"^[0-9a-f]{64}$")
TOOL_NAMES = (
    "read_email",
    "find_po_line",
    "supplier_history",
    "expected_arrival",
    "stock_and_supply",
    "impact",
    "propose_action",
    "draft_supplier_email",
    "log_decision",
)


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def cases(package_dir: Path) -> dict[str, Any]:
    return load_cases(package_dir)


@pytest.fixture(scope="module")
def ctx(package_dir: Path) -> Iterator[ToolContext]:
    context = make_ctx(package_dir)
    yield context
    context.data.close()


def _event_record(ctx: ToolContext, event: Row) -> EventRecord:
    out = read_email.run(ctx, ReadEmailInput(email_id=event["email_id"]))
    return next(e for e in out.events if e.event_id == event["event_id"])


def _proposal(ctx: ToolContext, event: Row, action: Proposal | None = None) -> ProposeActionOutput:
    imp = impact.run(ctx, ImpactInput(event_id=event["event_id"]))
    out = propose_action.run(ctx, ProposeActionInput(impact=imp))
    if action is None:
        return out
    partial = (
        {"partial_qty": 7.0, "partial_by": date(2025, 7, 4)} if action == "ask_partial" else {}
    )
    return out.model_copy(update={"action": action, **partial})


class ScriptedProvider:
    """Returns a fixed transform of the template, or raises."""

    model = "scripted"

    def __init__(self, transform: Any) -> None:
        self._transform = transform

    def status(self) -> ProviderStatus:
        return ProviderStatus(True, self.model, True)

    def rephrase(self, text: str, language: str) -> str:
        result: str = self._transform(text)
        return result


# ---------------------------------------------------------------- draft: refusals
def test_draft_refuses_a_medium_link(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "medium_confidence")
    record = _event_record(ctx, event)
    assert record.match_confidence == "medium"
    out = draft.run(
        ctx, DraftSupplierEmailInput(proposal=_proposal(ctx, event, "chase"), event=record)
    )
    assert out.drafted is False and out.refused_reason == draft.REFUSE_CONFIDENCE
    assert out.subject == "" and out.body == "" and out.source == "none"
    assert out.draft_only is True and out.event_id == event["event_id"]
    assert_no_truth(out)


def test_draft_of_an_accept_asks_for_the_date_in_writing(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "on_time_confirmation")
    proposal = _proposal(ctx, event)
    assert proposal.action == "accept"
    out = draft.run(
        ctx, DraftSupplierEmailInput(proposal=proposal, event=_event_record(ctx, event))
    )
    assert out.drafted is True and out.refused_reason is None
    assert "accept" not in out.body.lower() and "accett" not in out.body.lower()


# ---------------------------------------------------------------- draft: template facts
@pytest.mark.parametrize("language", get_args(Language))
@pytest.mark.parametrize("action", ["chase", "chase_and_reconfirm_customers", "ask_partial"])
def test_draft_template_states_the_facts(
    ctx: ToolContext, cases: dict[str, Any], action: Proposal, language: Language
) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    record = _event_record(ctx, event)
    proposal = _proposal(ctx, event, action)
    out = draft.run(
        ctx, DraftSupplierEmailInput(proposal=proposal, event=record, language=language)
    )
    assert out.drafted is True and out.refused_reason is None and out.draft_only is True
    assert out.source == "llm" and out.fallback_reason is None  # the fake keeps every fact
    code = order_code(record.po_line)
    number, line = code.split(" /")
    assert code in out.subject and number in out.body
    assert (f"riga {line}" if language == "it" else f"line {line}") in out.body
    assert f"{record.qty_used:g}" in out.body and (record.item or "") in out.body
    assert record.d_original is not None
    assert record.d_original.strftime("%d/%m/%Y") in out.body
    assert record.new_date.strftime("%d/%m/%Y") in out.body
    if action == "ask_partial":
        assert "7" in out.body and "04/07/2025" in out.body
    greeting = "Gentile fornitore" if language == "it" else "Dear supplier"
    assert out.body.startswith(greeting)
    assert not draft.draft_numbers_unknown(f"{out.subject}\n{out.body}", proposal, record, None)
    assert_no_truth(out)


def test_draft_order_code_shape(ctx: ToolContext, cases: dict[str, Any]) -> None:
    record = _event_record(ctx, event_of_case(ctx, cases, "two_pos_one_item"))
    code = order_code(record.po_line)
    assert re.fullmatch(r"O\d{4}\d{8} /\d+", code) and code.endswith(f" /{record.po_line.r}")


# ---------------------------------------------------------------- draft: provider paths
def test_draft_keeps_a_rewording_that_keeps_the_facts(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    record, proposal = _event_record(ctx, event), _proposal(ctx, event, "chase")
    polite = ToolContext(
        data=ctx.data, provider=ScriptedProvider(lambda t: t.replace("Gentile", "Spettabile"))
    )
    out = draft.run(polite, DraftSupplierEmailInput(proposal=proposal, event=record))
    assert out.source == "llm" and out.body.startswith("Spettabile") and out.fallback_reason is None
    fake = draft.run(
        ToolContext(data=ctx.data, provider=FakeProvider()),
        DraftSupplierEmailInput(proposal=proposal, event=record, language="en"),
    )
    assert fake.source == "llm" and fake.drafted is True


def test_draft_falls_back_when_the_provider_drops_a_number(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    record, proposal = _event_record(ctx, event), _proposal(ctx, event, "chase")
    template = step_draft.render(proposal, record, "it")[1]
    lossy = ToolContext(
        data=ctx.data,
        provider=ScriptedProvider(
            lambda t: t.replace(record.new_date.strftime("%d/%m/%Y"), "presto")
        ),
    )
    out = draft.run(lossy, DraftSupplierEmailInput(proposal=proposal, event=record))
    assert out.source == "template" and out.body == template
    assert out.fallback_reason is not None and out.fallback_reason.startswith("fact missing")


def test_draft_falls_back_when_the_provider_raises(ctx: ToolContext, cases: dict[str, Any]) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    record, proposal = _event_record(ctx, event), _proposal(ctx, event, "chase")

    def boom(_text: str) -> str:
        raise RuntimeError("no model")

    broken = ToolContext(data=ctx.data, provider=ScriptedProvider(boom))
    out = draft.run(broken, DraftSupplierEmailInput(proposal=proposal, event=record))
    assert out.source == "template" and out.fallback_reason == "provider error: RuntimeError"
    assert out.body == step_draft.render(proposal, record, "it")[1] and out.drafted is True


# ---------------------------------------------------------------- log_decision
def _decision(event_id: int = 7, **overrides: Any) -> LogDecisionInput:
    base: dict[str, Any] = {
        "event_id": event_id,
        "proposal": "chase",
        "planner_action": "accept",
        "reason": "ok",
        "actor": "planner@test",
        "as_of": date(2025, 6, 16),
    }
    return LogDecisionInput(**{**base, **overrides})


def test_log_decision_in_memory(ctx: ToolContext) -> None:
    log = MemoryDecisionLog()
    local = ToolContext(data=ctx.data, decisions=log)
    first = log_decision.run(local, _decision())
    second = log_decision.run(local, _decision(event_id=8, planner_action="reject"))
    assert (first.entry_id, second.entry_id) == (1, 2) and first.event_id == 7
    assert first.sources == ("audit_log",) and first.as_of == date(2025, 6, 16)
    assert first.logged_at.tzinfo is not None and first.logged_at <= datetime.now(UTC)
    assert [e.planner_action for _, _, e in log.entries] == ["accept", "reject"]
    assert_no_truth(first)


@pytest.mark.db
def test_log_decision_writes_one_audit_row(clean_db: str, ctx: ToolContext) -> None:
    event_id = 990_001
    with session_scope() as s:
        local = ToolContext(data=ctx.data, decisions=AuditDecisionLog(s))
        payload = _decision(event_id=event_id, reason="partial agreed").model_dump(mode="json")
        out = registry.call(local, "log_decision", payload)
        assert isinstance(out, LogDecisionOutput) and out.event_id == event_id
        entry_id = out.entry_id
    with session_scope() as s:
        rows = s.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == str(event_id), AuditLog.action == DECISION_ACTION
            )
        ).all()
        assert len(rows) == 1 and rows[0].id == entry_id
        assert rows[0].entity_type == "delay_event" and rows[0].actor == "planner@test"
        assert rows[0].details == {
            "proposal": "chase",
            "planner_action": "accept",
            "reason": "partial agreed",
            "as_of": "2025-06-16",
            "event_id": event_id,  # no such event: no key, the row keeps the bare id
        }
        assert rows[0].at == out.logged_at


# ---------------------------------------------------------------- registry
def test_registry_has_the_nine_tools() -> None:
    assert tuple(registry.TOOLS) == TOOL_NAMES
    for name, spec in registry.TOOLS.items():
        assert spec.name == name and spec.description
    listed = registry.schemas()
    assert [s["name"] for s in listed] == list(TOOL_NAMES)
    for entry in listed:
        assert "properties" in entry["parameters"] and entry["description"]


def test_proposal_literal_matches_the_reference() -> None:
    assert get_args(Proposal) == PROPOSALS


def test_registry_call_traces_a_success(ctx: ToolContext, cases: dict[str, Any]) -> None:
    before = len(ctx.traces)
    out = registry.call(ctx, "read_email", {"email_id": cases["fan_out"]["email_id"]})
    assert isinstance(out, ReadEmailOutput) and len(out.events) > 0
    assert len(ctx.traces) == before + 1
    trace = ctx.traces[-1]
    assert trace.tool == "read_email" and trace.ok is True and trace.duration_ms >= 0
    assert HEX64.match(trace.input_hash) and HEX64.match(trace.output_hash)
    assert cases["fan_out"]["email_id"] not in (trace.input_hash, trace.output_hash)


@pytest.mark.parametrize(
    ("name", "payload", "error"),
    [
        ("read_email", {}, "ValidationError"),
        ("impact", {"event_id": "x"}, "ValidationError"),
        ("impact", {"event_id": 10**9}, "LookupError"),
        ("find_po_line", {"as_of": "2025-06-16"}, "ValidationError"),
        ("no_such_tool", {}, "LookupError"),
    ],
)
def test_registry_call_returns_an_error_record(
    ctx: ToolContext, name: str, payload: dict[str, Any], error: str
) -> None:
    out = registry.call(ctx, name, payload)
    assert isinstance(out, ToolErrorOutput) and out.tool == name and out.error == error
    assert ctx.traces[-1].tool == name and ctx.traces[-1].ok is False


def test_registry_call_runs_every_tool_to_its_output_model(
    ctx: ToolContext, cases: dict[str, Any]
) -> None:
    event = event_of_case(ctx, cases, "two_pos_one_item")
    as_of = event["as_of"].isoformat()
    imp = registry.call(ctx, "impact", {"event_id": event["event_id"]})
    sup = registry.call(ctx, "supplier_history", {"supplier": event["po_supplier"], "as_of": as_of})
    stock = registry.call(ctx, "stock_and_supply", {"item": event["item"], "as_of": as_of})
    prop = registry.call(
        ctx,
        "propose_action",
        {
            "impact": imp.model_dump(mode="json"),
            "supply": stock.model_dump(mode="json"),
            "supplier": sup.model_dump(mode="json"),
        },
    )
    email = registry.call(ctx, "read_email", {"email_id": event["email_id"]})
    assert isinstance(email, ReadEmailOutput)
    drafted = registry.call(
        ctx,
        "draft_supplier_email",
        {
            "proposal": prop.model_dump(mode="json"),
            "event": email.events[0].model_dump(mode="json"),
        },
    )
    arrival = registry.call(ctx, "expected_arrival", {"event_id": event["event_id"]})
    lines = registry.call(ctx, "find_po_line", {"email_id": event["email_id"], "as_of": as_of})
    for name, out in (
        ("impact", imp),
        ("supplier_history", sup),
        ("stock_and_supply", stock),
        ("propose_action", prop),
        ("draft_supplier_email", drafted),
        ("expected_arrival", arrival),
        ("find_po_line", lines),
    ):
        assert isinstance(out, registry.TOOLS[name].output_model), name
        assert_no_truth(out)
