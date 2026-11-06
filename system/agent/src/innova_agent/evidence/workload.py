"""`evidence workload`: how many predicted-late lines each selection rule would alert, per week.

From `risk_scores` only (no chain): for every scoring Monday of the set in [from, to], the lines
the pipeline would keep (`pipeline.predicted.select_predicted`: ordered and open at the Monday,
open qty > 0, no announced event on or before it) under each rule. Precision is against the
PO-line truth (`truth.py`, hindsight, scoring only).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from innova_agent.evidence.report import Stat
from innova_agent.evidence.stats import mean, quantile, share, wilson
from innova_agent.evidence.truth import Truth
from innova_agent.pipeline.options import PipelineOptions
from steps.s08_supplier_score.predicted import select_predicted
from steps.shared.data.base import ChainData, PoLineKey, norm_key

TOP_KS = (20, 50, 100)
P_MINS = (0.5, 0.6, 0.7, 0.8)
WORKING_DAYS_PER_WEEK = 5
SECTION = "predicted-late workload"


@dataclass(frozen=True)
class Rule:
    label: str
    options: PipelineOptions


def rules(scored_by: str) -> list[Rule]:
    return [
        Rule(
            f"top {k}",
            PipelineOptions(risk_scored_by=scored_by, risk_selection="top_k", risk_top_k=k),
        )
        for k in TOP_KS
    ] + [
        Rule(
            f"p_late >= {p:g}",
            PipelineOptions(risk_scored_by=scored_by, risk_selection="p_min", risk_p_min=p),
        )
        for p in P_MINS
    ]


def scoring_mondays(data: ChainData, start: date, end: date, scored_by: str) -> list[date]:
    """The set's scoring dates within [start, end] (`risk_scores.as_of`; Mondays in the
    contract), found through the as_of-safe reader: each Monday's latest list."""
    found: list[date] = []
    day = start
    while day <= end:
        rows = data.risk_scores(day, scored_by)
        if rows and rows[0]["as_of"] >= start and rows[0]["as_of"] not in found:
            found.append(rows[0]["as_of"])
        day = date.fromordinal(day.toordinal() + 1)
    return found


@dataclass(frozen=True)
class WeekCount:
    monday: date
    lines: tuple[PoLineKey, ...]


def selected_per_week(data: ChainData, mondays: Sequence[date], rule: Rule) -> list[WeekCount]:
    out = []
    for monday in mondays:
        selection = select_predicted(data, monday, rule.options)
        keys = tuple(
            norm_key((str(s.line["a"]), str(s.line["s"] or ""), str(s.line["n"]), str(s.line["r"])))
            for s in selection.lines
        )
        out.append(WeekCount(monday, keys))
    return out


def rule_stats(label: str, weeks: Sequence[WeekCount], truth: Truth) -> list[Stat]:
    per_week = [float(len(w.lines)) for w in weeks]
    lines = [k for w in weeks for k in w.lines]
    real = sum(k in truth.po_late for k in lines)
    low, high = wilson(real, len(lines))
    weekly_mean = mean(per_week)
    return [
        Stat(SECTION, label, "alerts/week p50", quantile(per_week, 0.5), len(per_week)),
        Stat(SECTION, label, "alerts/week p90", quantile(per_week, 0.9), len(per_week)),
        Stat(
            SECTION,
            label,
            "alerts/working day",
            weekly_mean / WORKING_DAYS_PER_WEEK if weekly_mean is not None else None,
            len(per_week),
        ),
        Stat(SECTION, label, "precision", share(real, len(lines)), len(lines), low, high),
    ]


def workload_stats(
    data: ChainData, truth: Truth, start: date, end: date, scored_by: str
) -> list[Stat]:
    mondays = scoring_mondays(data, start, min(end, data.export_date), scored_by)
    stats = [Stat("run", "all", "scoring weeks", len(mondays))]
    for rule in rules(scored_by):
        stats += rule_stats(rule.label, selected_per_week(data, mondays, rule), truth)
    return stats
