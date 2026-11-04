"""The nine tools by name (docs/reference/agent-plan.md §3): schemas for the assistant and one
`call` entry point that validates the payload, runs the tool, records a `ToolTrace` (hashes only)
and turns a tool's refusal into a `ToolErrorOutput` instead of an exception."""

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from innova_agent.tools import (
    draft_supplier_email,
    expected_arrival,
    find_po_line,
    impact,
    log_decision,
    propose_action,
    read_email,
    stock_and_supply,
    supplier_history,
)
from innova_agent.tools import models as m
from innova_agent.tools.context import ToolContext, ToolTrace

ToolFn = Callable[[ToolContext, Any], BaseModel]
HANDLED_ERRORS = (ValidationError, ValueError, LookupError)
"""Refusals a tool may raise (`AsOfError` is a `ValueError`, `KeyError` a `LookupError`)."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    fn: ToolFn


def _spec(
    name: str, description: str, inp: type[BaseModel], out: type[BaseModel], fn: ToolFn
) -> tuple[str, ToolSpec]:
    return name, ToolSpec(name, description, inp, out, fn)


TOOLS: dict[str, ToolSpec] = dict(
    [
        _spec(
            "read_email",
            "The delay events of one email (fields only, no body).",
            m.ReadEmailInput,
            m.ReadEmailOutput,
            read_email.run,
        ),
        _spec(
            "find_po_line",
            "Candidate PO lines for an email, or for an order number and item, as of a date.",
            m.FindPoLineInput,
            m.FindPoLineOutput,
            find_po_line.run,
        ),
        _spec(
            "supplier_history",
            "Supplier lateness and p80 re-slip known before as_of.",
            m.SupplierHistoryInput,
            m.SupplierHistoryOutput,
            supplier_history.run,
        ),
        _spec(
            "expected_arrival",
            "Arrival date(s) of the delayed line, announced or with the supplier's re-slip.",
            m.ExpectedArrivalInput,
            m.ExpectedArrivalOutput,
            expected_arrival.run,
        ),
        _spec(
            "stock_and_supply",
            "Stock at as_of (or unknown) and the item's other open PO lines.",
            m.StockAndSupplyInput,
            m.StockAndSupplyOutput,
            stock_and_supply.run,
        ),
        _spec(
            "impact",
            "Production orders and customer lines hit by the event; optional what-if arrivals.",
            m.ImpactInput,
            m.ImpactOutput,
            impact.run,
        ),
        _spec(
            "propose_action",
            "Action, urgency and reason from the impact (plus supply and supplier history).",
            m.ProposeActionInput,
            m.ProposeActionOutput,
            propose_action.run,
        ),
        _spec(
            "draft_supplier_email",
            "Draft (never sent) to the supplier for a chase or partial request.",
            m.DraftSupplierEmailInput,
            m.DraftSupplierEmailOutput,
            draft_supplier_email.run,
        ),
        _spec(
            "log_decision",
            "Append the planner's decision on an event to the audit log.",
            m.LogDecisionInput,
            m.LogDecisionOutput,
            log_decision.run,
        ),
    ]
)


def schemas() -> list[dict[str, Any]]:
    """Tool schemas for the assistant: name, description, JSON schema of the input."""
    return [
        {
            "name": s.name,
            "description": s.description,
            "parameters": s.input_model.model_json_schema(),
        }
        for s in TOOLS.values()
    ]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _hash_payload(payload: dict[str, Any]) -> str:
    return _sha256(json.dumps(payload, sort_keys=True, default=str))


def call(ctx: ToolContext, name: str, payload: dict[str, Any]) -> BaseModel:
    """Validate `payload` with the tool's input model, run it, trace it. Refusals (bad payload,
    as_of, unknown ids, unknown tool) come back as `ToolErrorOutput`."""
    started = time.perf_counter()
    spec = TOOLS.get(name)
    output: BaseModel
    try:
        if spec is None:
            raise LookupError(f"unknown tool: {name}")
        output = spec.fn(ctx, spec.input_model.model_validate(payload))
        ok = isinstance(output, spec.output_model)
        if not ok:
            raise TypeError(f"{name} returned {type(output).__name__}")
    except HANDLED_ERRORS as exc:
        output, ok = m.ToolErrorOutput(tool=name, error=type(exc).__name__, message=str(exc)), False
    ctx.traces.append(
        ToolTrace(
            tool=name,
            input_hash=_hash_payload(payload),
            output_hash=_sha256(output.model_dump_json()),
            duration_ms=int((time.perf_counter() - started) * 1000),
            ok=ok,
        )
    )
    return output
