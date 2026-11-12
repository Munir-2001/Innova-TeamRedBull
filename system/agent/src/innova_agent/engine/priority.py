"""Priority = risk × impact × urgency (deterministic, documented in docs/reference/decisions.md)."""

from innova_agent.readmodel.domain import LineView
from steps.shared.workdays import working_days_between

STATE_WEIGHT = {
    "overdue": 1.0,
    "confirmed_late": 0.85,
    "at_risk": 0.7,
    "awaiting_confirmation": 0.5,
    "ordered": 0.35,
    "confirmed_on_time": 0.25,
    "shipped": 0.1,
    "received": 0.0,
    "cancelled": 0.0,
}
MAX_IMPACT = 4.0  # 1 + 0.5 × up to 4 customer lines + 0.25 × up to 4 production orders
URGENT_WD = 10  # customer due within 10 wd raises urgency linearly up to ×2
MAX_SCORE = 1.0 * MAX_IMPACT * 2.0 * 100


def score(view: LineView) -> float:
    """0..MAX_SCORE. Risk = worst of state weight and model score; impact = what waits on it;
    urgency = how close the earliest affected customer due date is."""
    f = view.facts
    risk = max(STATE_WEIGHT.get(view.state, 0.0), (view.risk_score or 0) / 100)
    impact = 1 + 0.5 * min(f.customer_lines, 4) + 0.25 * min(f.prod_orders, 4)
    urgency = 1.0
    if f.earliest_customer_due is not None:
        slack = working_days_between(view.as_of, f.earliest_customer_due)
        urgency = 1 + (URGENT_WD - min(max(slack, 0), URGENT_WD)) / URGENT_WD
    return round(risk * impact * urgency * 100, 1)
