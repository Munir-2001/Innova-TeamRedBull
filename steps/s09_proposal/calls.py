# Step 9 · Proposal: calls a tool through the registry and raises if it fails.
# Input -> output: tool name + input -> tool output.
# Called by: s09_proposal/chain.py.
"""One way for the pipeline to call a tool: through the registry (so every call is traced), with
the output checked against the expected model. The daily run is fixed code: a tool error there is
a bug, not a branch, so it raises `PipelineError` instead of being handled."""

from typing import Any

from pydantic import BaseModel

from innova_agent.tools import registry
from innova_agent.tools.context import ToolContext
from innova_agent.tools.models import ToolErrorOutput


class PipelineError(RuntimeError):
    """A tool refused or failed inside the fixed pipeline."""

    def __init__(self, tool: str, message: str) -> None:
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


def call[Out: BaseModel](
    ctx: ToolContext, name: str, payload: dict[str, Any], out: type[Out]
) -> Out:
    """`registry.call` + the check that the answer is an `out` (a `ToolErrorOutput` raises)."""
    result = registry.call(ctx, name, payload)
    if isinstance(result, ToolErrorOutput):
        raise PipelineError(name, f"{result.error}: {result.message}")
    if not isinstance(result, out):
        raise PipelineError(name, f"returned {type(result).__name__}, expected {out.__name__}")
    return result


def dump(model: BaseModel) -> dict[str, Any]:
    """A tool output as a JSON-ready payload for the next tool (dates as ISO strings)."""
    return model.model_dump(mode="json")
