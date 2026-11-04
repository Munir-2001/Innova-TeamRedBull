"""Thresholds for state, risk and follow-up preview rules (spec §2). Defaults match the spec;
Settings will make them editable."""

from dataclasses import dataclass, field
from datetime import date

DEFAULT_DO_NOT_CHASE = ("19013047",)  # agent/forwarder account (data dictionary §2)


@dataclass(frozen=True)
class RulesConfig:
    no_confirmation_wd: int = 3
    no_reply_wd: int = 2
    need_date_near_wd: int = 5
    overdue_no_news_days: int = 5
    high_risk_score: int = 70
    max_per_supplier_week: int = 3
    at_risk_score: int = 60
    horizon_wd: int = 10
    supplier_late_rate: float = 0.3
    supplier_min_lines: int = 5
    late_days: int = 7  # dictionary: late = more than 7 days after the reference date
    do_not_chase: frozenset[str] = field(default_factory=lambda: frozenset(DEFAULT_DO_NOT_CHASE))
    # supplier account -> extra closure days (holidays beyond the Italian calendar)
    supplier_closures: dict[str, frozenset[date]] = field(default_factory=dict)

    def thresholds(self) -> dict[str, int]:
        return {
            "no_confirmation_wd": self.no_confirmation_wd,
            "no_reply_wd": self.no_reply_wd,
            "need_date_near_wd": self.need_date_near_wd,
            "overdue_no_news_days": self.overdue_no_news_days,
            "high_risk_score": self.high_risk_score,
            "max_per_supplier_week": self.max_per_supplier_week,
        }
