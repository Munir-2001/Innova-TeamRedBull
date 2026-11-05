# Step 9 · Proposal: the knobs of the daily run (predicted-line selection, draft language).
# Input -> output: settings -> PipelineOptions.
# Called by: s09_proposal/run.py, the API.
"""`PipelineOptions`: the knobs of the daily run (docs/reference/agent-plan.md §4), from settings or
tests."""

from dataclasses import dataclass
from typing import Literal, cast, get_args

from innova_agent.config import Settings
from innova_agent.tools.models import ArrivalMode, Language
from steps.shared.data.base import HONEST_SET

RiskSelection = Literal["top_k", "p_min"]
"""`top_k` = the first k lines of the week's list (sorted by p_late desc); `p_min` = every line
with `p_late >= p_min`."""


@dataclass(frozen=True)
class PipelineOptions:
    mode: ArrivalMode = "announced"
    risk_scored_by: str = HONEST_SET
    risk_selection: RiskSelection = "top_k"
    risk_top_k: int = 50
    risk_p_min: float = 0.6
    include_predicted: bool = True
    draft_language: Language = "it"

    def __post_init__(self) -> None:
        if self.risk_selection not in get_args(RiskSelection):
            raise ValueError(f"risk_selection must be top_k or p_min, not {self.risk_selection!r}")
        if self.risk_top_k < 0:
            raise ValueError("risk_top_k must be >= 0")
        if not 0.0 <= self.risk_p_min <= 1.0:
            raise ValueError("risk_p_min must be within [0, 1]")

    @property
    def risk_selection_text(self) -> str:
        """`top_k=50` or `p_min=0.6` (the summary's `risk_selection`)."""
        if self.risk_selection == "top_k":
            return f"top_k={self.risk_top_k}"
        return f"p_min={self.risk_p_min:g}"

    @classmethod
    def from_settings(cls, settings: Settings) -> "PipelineOptions":
        return cls(
            risk_scored_by=settings.risk_scored_by,
            risk_selection=cast(RiskSelection, settings.risk_selection),
            risk_top_k=settings.risk_top_k,
            risk_p_min=settings.risk_p_min,
        )
