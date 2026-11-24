"""`evidence value`: hours and euros per year from the replay and the what-if.

- reviewing: review units per day × working days per year × minutes per review / 60
  (a review unit = an announced event, or a predicted PO line within its scoring week: the
  weekly list is reviewed once, not every day it is shown)
- saved: chases per day (review units whose proposal is not `accept`) × working days per year ×
  minutes saved per automated chase / 60
- avoided: mean late customer lines avoided (what-if), scaled from the window to a year, ×
  the cost of one late customer line
- net = (saved − reviewing) hours × hourly cost + avoided euros

The costs come from a YAML file (`config/costs.example.yaml` holds placeholders; Innova supplies
the real ones, #15). Its optional `source` names where the figures come from; missing or
`placeholder` marks every report built on them as placeholder costs.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from innova_agent.evidence.replay import Alert
from innova_agent.evidence.report import Stat
from innova_agent.evidence.whatif import Simulation

COST_KEYS = (
    "minutes_per_alert_review",
    "minutes_saved_per_chase_automated",
    "planner_hourly_eur",
    "late_customer_line_cost_eur",
    "working_days_per_year",
)
MINUTES_PER_HOUR = 60
SECTION = "value per year"
PLACEHOLDER = "placeholder"


class CostsError(ValueError):
    """The costs file is missing a key or holds a non-numeric / negative value."""


@dataclass(frozen=True)
class Costs:
    minutes_per_alert_review: float
    minutes_saved_per_chase_automated: float
    planner_hourly_eur: float
    late_customer_line_cost_eur: float
    working_days_per_year: float
    # a file without a source is treated as placeholders: no figure is shown as Innova's by default
    source: str = PLACEHOLDER

    @property
    def is_placeholder(self) -> bool:
        return self.source.strip().lower() == PLACEHOLDER


def costs_label(costs: Costs, file_name: str) -> str:
    """The report's `costs` line: placeholder costs say so, real ones carry their source."""
    if costs.is_placeholder:
        return f"{file_name}: PLACEHOLDER costs, not Innova figures (illustrative only, #15)"
    return f"{file_name}: source {costs.source}"


def parse_costs(raw: Mapping[str, object]) -> Costs:
    missing = [k for k in COST_KEYS if k not in raw]
    if missing:
        raise CostsError(f"costs file is missing: {', '.join(missing)}")
    values: dict[str, float] = {}
    for key in COST_KEYS:
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise CostsError(f"costs: {key} must be a number >= 0")
        values[key] = float(value)
    source = raw.get("source", PLACEHOLDER)
    if not isinstance(source, str) or not source.strip():
        raise CostsError("costs: source must be a non-empty text (e.g. placeholder)")
    return Costs(**values, source=source)


def load_costs(path: Path) -> Costs:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise CostsError("costs file must be a YAML mapping")
    return parse_costs(loaded)


@dataclass(frozen=True)
class Workload:
    """From the replay: review units and chases per replayed day, and the window length."""

    reviews_per_day: float
    chases_per_day: float
    window_working_days: int


@dataclass(frozen=True)
class Value:
    label: str
    review_hours: float
    saved_hours: float
    avoided_lines: float
    avoided_eur: float
    net_eur: float


def value_for(costs: Costs, work: Workload, sim: Simulation) -> Value:
    days = costs.working_days_per_year
    review_hours = work.reviews_per_day * days * costs.minutes_per_alert_review / MINUTES_PER_HOUR
    saved_hours = (
        work.chases_per_day * days * costs.minutes_saved_per_chase_automated / MINUTES_PER_HOUR
    )
    scale = days / work.window_working_days if work.window_working_days else 0.0
    avoided_lines = sim.mean_avoided * scale
    avoided_eur = avoided_lines * costs.late_customer_line_cost_eur
    net = (saved_hours - review_hours) * costs.planner_hourly_eur + avoided_eur
    return Value(sim.label, review_hours, saved_hours, avoided_lines, avoided_eur, net)


def value_stats(values: Sequence[Value]) -> list[Stat]:
    stats: list[Stat] = []
    for v in values:
        stats += [
            Stat(SECTION, v.label, "hours reviewing alerts", v.review_hours),
            Stat(SECTION, v.label, "hours saved (automated chases)", v.saved_hours),
            Stat(SECTION, v.label, "late customer lines avoided", v.avoided_lines),
            Stat(SECTION, v.label, "EUR from avoided late lines", v.avoided_eur),
            Stat(SECTION, v.label, "net EUR", v.net_eur),
        ]
    return stats


def replay_workload(alerts: Sequence[Alert], window_working_days: int) -> Workload:
    """Review units and chases (proposal not `accept`) per working day of the window. With
    `--step-days` > 1 the announced units of skipped days are missed (approximate)."""
    units = {a.review_unit: a.action for a in alerts}
    chases = sum(action != "accept" for action in units.values())
    per_day = 1 / window_working_days if window_working_days else 0.0
    return Workload(len(units) * per_day, chases * per_day, window_working_days)
