"""Request and answer shapes of the assistant panel (`POST /ui/events/{key}/assistant`)."""

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from innova_agent.assistant.router import Kind, Language

QUESTION_MAX = 500

FactValue = str | int | float | None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WhatIfRequest(Strict):
    """Explicit what-if fields (they override what the question says)."""

    date: dt.date
    qty: float | None = Field(default=None, gt=0, description="pieces arriving on `date`")
    fraction: float | None = Field(
        default=None, gt=0, le=1, description="share of the event qty arriving on `date`"
    )

    @model_validator(mode="after")
    def _one_share(self) -> "WhatIfRequest":
        if self.qty is not None and self.fraction is not None:
            raise ValueError("give qty or fraction, not both")
        return self


class AssistantRequest(Strict):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=QUESTION_MAX)
    ]
    what_if: WhatIfRequest | None = None
    lang: Language | None = Field(
        default=None,
        description="UI language: the answer's language when the question's is ambiguous",
    )
    actor: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = Field(
        default=None, description="who asked (the audit row's actor); none = `agent`"
    )


class ToolCall(Strict):
    """One tool the answer called: its name and input. A tool output passed on as input is shown
    by reference (`"output of impact (what-if)"`), not repeated."""

    name: str
    input: dict[str, Any]


class AssistantAnswer(Strict):
    kind: Kind
    text: str
    language: Language
    tools_called: tuple[ToolCall, ...]
    numbers_ok: bool = Field(description="every number in `text` comes from a tool output")
    facts: dict[str, FactValue] = Field(description="the key numbers shown, by name")
    as_of: dt.date
    key: str
    estimated: bool = Field(description="true for a predicted item or a what-if: our estimate")
    source: Literal["rules", "llm"] = Field(
        default="rules", description="'llm' = the model loop answered; 'rules' = the templates"
    )
    fallback_reason: str | None = Field(
        default=None, description="why the model loop fell back to the rules (null otherwise)"
    )
    model: str | None = Field(default=None, description="the model tried (null in rules mode)")
