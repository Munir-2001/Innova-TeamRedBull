"""Supplier scorecard metrics."""

from datetime import date

from innova_agent.readmodel import supplier_stats as st
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import build_view
from tests.readmodel_helpers import DATA_END, ORDER, email, facts

CFG = RulesConfig()
AS_OF = date(2025, 8, 29)


def test_reply_times_pair_each_question_with_the_next_answer() -> None:
    emails = [
        email(1, ORDER, "innova_to_supplier", "purchase_order"),
        email(2, date(2025, 6, 4), new_date=date(2025, 6, 25)),
        email(3, date(2025, 6, 10), "innova_to_supplier", "status_request"),
        email(4, date(2025, 6, 11), "innova_to_supplier", "solicitation"),
        email(5, date(2025, 6, 13), event="new_delivery_date"),
        email(6, date(2025, 6, 16), "innova_to_supplier", "reply"),
        email(7, date(2025, 6, 17), event="shipping_notice", thread="T-2"),
    ]
    assert st.reply_times(emails) == [2, 3]


def test_line_level_metrics() -> None:
    line = facts(
        email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),
        email(2, date(2025, 6, 20), event="delay_notice", new_date=date(2025, 7, 4)),
        d_received=date(2025, 7, 8),
        closed_flag="S",
    )
    view = build_view(line, AS_OF, DATA_END, CFG)
    assert st.confirmation_lag(view) == 2
    assert st.warning_leads(view) == [3]
    assert st.revised_promise_met(view) is True
    assert st.is_late(view) is True  # 8 days after need date


def test_compute_and_trend() -> None:
    on_time = facts(
        email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),
        d_received=date(2025, 6, 26),
        closed_flag="S",
        r="1",
    )
    late = facts(
        email(2, date(2025, 6, 4), new_date=date(2025, 7, 15), reason=None),
        d_received=date(2025, 7, 16),
        closed_flag="S",
        r="2",
    )
    open_line = facts(r="3")
    views = [build_view(x, AS_OF, DATA_END, CFG) for x in (on_time, late, open_line)]
    stats = st.compute(views)["19011374"]
    assert (stats.received_lines, stats.late_rate, stats.confirmation_lag_wd) == (2, 0.5, 2.0)
    assert stats.revised_promise_reliability is None and stats.warning_lead_wd is None
    trend = st.weekly_trend(views, AS_OF, 12)
    assert len(trend) == 12 and trend[-1][0] == AS_OF
    assert sum(n for _, _, n in trend) == 2
    assert all(rate is None for _, rate, n in trend if n == 0)


def test_reason_counts_dedupe_emails_and_skip_none_stated() -> None:
    shared = email(1, date(2025, 6, 10), event="delay_notice", reason="customs")
    views = [
        build_view(facts(shared, r="1"), AS_OF, DATA_END, CFG),
        build_view(facts(shared, email(2, date(2025, 6, 11), reason="none_stated"),
                         email(3, date(2025, 6, 12), event="delay_notice", reason="strike"),
                         r="2"), AS_OF, DATA_END, CFG),
    ]  # fmt: skip
    assert st.reason_counts(views) == [("customs", 1), ("strike", 1)]
