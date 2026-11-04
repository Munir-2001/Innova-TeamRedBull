"""Shared helpers of the tool tests: the module-scoped synthetic package, a context over it, the
event of a named case, and the truth-column check on every output."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from innova_agent.data.contract_data import ContractData
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import CASES_FILE, write_contract
from innova_agent.tools.context import ToolContext

Row = dict[str, Any]


def make_package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("contract")
    write_contract(ChainConfig(), out)
    return out


def load_cases(package_dir: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((package_dir / CASES_FILE).read_text("utf-8"))
    return loaded


def make_ctx(package_dir: Path) -> ToolContext:
    return ToolContext(data=ContractData(package_dir))


def events_of_case(ctx: ToolContext, cases: dict[str, Any], case: str) -> list[Row]:
    email_id = str(cases[case]["email_id"])
    found = [e for e in ctx.data.events() if e["email_id"] == email_id]
    assert found, f"the synthetic package has no event for case {case}"
    return found


def event_of_case(ctx: ToolContext, cases: dict[str, Any], case: str) -> Row:
    events = events_of_case(ctx, cases, case)
    assert len(events) == 1, f"case {case} should have exactly one event"
    return events[0]


def _walk(value: Any) -> list[str]:
    if isinstance(value, dict):
        keys = [str(k) for k in value]
        for inner in value.values():
            keys += _walk(inner)
        return keys
    if isinstance(value, (list, tuple)):
        return [k for inner in value for k in _walk(inner)]
    return []


def assert_no_truth(output: BaseModel) -> None:
    """No key of the dumped output, at any depth, is a truth column (`t_*`)."""
    truthy = [k for k in _walk(output.model_dump()) if k.startswith("t_")]
    assert truthy == [], truthy
