# Step 9 · Proposal: the urgency of an event: High = a customer is late, Medium = production is hit
#   but customers hold, or the supplier score is poor, Low = covered / no demand (30 Oct note).
# Input -> output: the impact summary + the supplier's late share -> High / Medium / Low and the
#   rules that fired.
# Called by: the propose_action tool.
"""Urgency rules (CLAUDE.md, 30 Oct note). Innova sets the thresholds. No data is read: the input
is the impact summary and the supplier history the tools already computed. The returned trace lists
the rules that fired, for the assistant's "why"."""

from typing import Literal, Protocol

Urgency = Literal["High", "Medium", "Low"]

POOR_SUPPLIER_LATE_SHARE = 0.5
"""Late share at or above which a supplier counts as poor. Innova sets the thresholds."""


class _Summary(Protocol):
    @property
    def demands(self) -> int: ...
    @property
    def demands_hit(self) -> int: ...
    @property
    def customer_lines_hit(self) -> int: ...


class _Impact(Protocol):
    @property
    def summary(self) -> _Summary: ...


class _Supplier(Protocol):
    @property
    def late_share(self) -> float | None: ...


class UrgencyInput(Protocol):
    """What the rules read (the propose_action tool's input carries it)."""

    @property
    def impact(self) -> _Impact: ...
    @property
    def supplier(self) -> _Supplier | None: ...


# Step 9 · Proposal:
def urgency(inp: UrgencyInput) -> tuple[Urgency, list[str]]:
    s = inp.impact.summary
    if s.customer_lines_hit > 0:
        return "High", [f"customer lines late: {s.customer_lines_hit} -> High"]
    if s.demands_hit > 0:
        return "Medium", [f"production hit, customers hold: {s.demands_hit} demands -> Medium"]
    share = inp.supplier.late_share if inp.supplier is not None else None
    if share is not None and share >= POOR_SUPPLIER_LATE_SHARE and s.demands > 0:
        return "Medium", [
            f"supplier late share {share:.2f} >= {POOR_SUPPLIER_LATE_SHARE:.2f} "
            f"with {s.demands} demands -> Medium"
        ]
    return "Low", ["no demand hit -> Low" if s.demands > 0 else "no demand -> Low"]
