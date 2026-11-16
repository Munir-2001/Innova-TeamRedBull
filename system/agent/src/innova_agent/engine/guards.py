"""Guards (spec §2): which trigger candidates may become follow-ups today. Pure, ordered."""

from dataclasses import dataclass, field
from datetime import date

from innova_agent.engine import priority
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.config import RulesConfig
from steps.shared.workdays import working_days_between

WEEK_WD = 5


@dataclass(frozen=True)
class History:
    """What already exists at as_of: open follow-ups and follow-ups sent (supplier, date)."""

    open_keys: frozenset[str] = frozenset()
    open_threads: frozenset[str] = frozenset()
    sent: tuple[tuple[str, date], ...] = ()


@dataclass(frozen=True)
class Decision:
    kept: list[fu.Candidate] = field(default_factory=list)
    skipped: list[tuple[fu.Candidate, str]] = field(default_factory=list)


def _block_reason(c: fu.Candidate, history: History, cfg: RulesConfig, as_of: date) -> str | None:
    supplier = c.view.facts.supplier
    if supplier in cfg.do_not_chase:
        return "do_not_chase"
    if c.view.state in fu.NOT_CHASED_STATES:
        return "shipped_or_closed"
    if c.view.facts.key in history.open_keys:
        return "open_follow_up"
    if c.thread_id is not None and c.thread_id in history.open_threads:
        return "open_thread"
    if as_of in cfg.supplier_closures.get(supplier, frozenset()):
        return "supplier_closed"
    return None


def apply(
    candidates: list[fu.Candidate], history: History, cfg: RulesConfig, as_of: date
) -> Decision:
    """Most urgent first; at most `max_per_supplier_week` per supplier in any 5 working days."""
    ordered = sorted(
        candidates,
        key=lambda c: (-priority.score(c.view), fu.PRIORITY.index(c.trigger), c.view.facts.key),
    )
    recent: dict[str, int] = {}
    for supplier, day in history.sent:
        if day <= as_of and working_days_between(day, as_of) < WEEK_WD:
            recent[supplier] = recent.get(supplier, 0) + 1
    kept: list[fu.Candidate] = []
    skipped: list[tuple[fu.Candidate, str]] = []
    threads: set[str] = set()
    for c in ordered:
        reason = _block_reason(c, history, cfg, as_of)
        supplier = c.view.facts.supplier
        if reason is None and c.thread_id is not None and c.thread_id in threads:
            reason = "open_thread"  # one follow-up per thread, also within one run
        if reason is None and recent.get(supplier, 0) >= cfg.max_per_supplier_week:
            reason = "weekly_cap"
        if reason is not None:
            skipped.append((c, reason))
            continue
        kept.append(c)
        recent[supplier] = recent.get(supplier, 0) + 1
        if c.thread_id is not None:
            threads.add(c.thread_id)
    return Decision(kept=kept, skipped=skipped)
