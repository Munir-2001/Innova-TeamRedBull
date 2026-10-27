"""Pure domain rules: open lines, promises, state, thread state, risk reasons."""

from datetime import date

import pytest

from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import (
    build_view,
    current_promise,
    is_at_risk,
    is_open,
    promise_history,
    thread_state,
)
from tests.readmodel_helpers import DATA_END, NEED, ORDER, email, facts

CFG = RulesConfig()
AS_OF = date(2025, 6, 16)


@pytest.mark.parametrize(
    ("overrides", "as_of", "expected"),
    [
        ({}, AS_OF, True),
        ({"d_order": date(2025, 6, 20)}, AS_OF, False),  # ordered later
        ({"d_received": date(2025, 6, 20), "closed_flag": "S"}, AS_OF, True),  # received later
        ({"d_received": date(2025, 6, 10), "closed_flag": "S"}, AS_OF, False),
        ({"closed_flag": "S"}, AS_OF, False),  # closed without receipt: excluded (dictionary)
    ],
)
def test_is_open_follows_the_dictionary(
    overrides: dict[str, object], as_of: date, expected: bool
) -> None:
    assert is_open(facts(**overrides), as_of) is expected


def test_promise_history_uses_only_qualifying_email_dates() -> None:
    line = facts(
        email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),
        email(2, date(2025, 6, 5), event="question_or_info", new_date=date(2025, 6, 1)),
        email(3, date(2025, 6, 6), event="new_delivery_date", new_date=date(2025, 6, 25)),
        email(4, date(2025, 6, 9), event="delay_notice", new_date=date(2035, 7, 1)),
        email(5, date(2025, 6, 10), event="anticipation", new_date=date(2025, 6, 20),
              affects="no"),
        email(6, date(2025, 6, 11), direction="innova_to_supplier", event="expedite_request",
              new_date=date(2025, 6, 20)),
        email(7, date(2025, 6, 12), event="delay_notice", new_date=date(2025, 7, 10)),
    )  # fmt: skip
    history = promise_history(line, AS_OF, DATA_END)
    assert [(p.date, p.known_on, p.email_id) for p in history] == [
        (date(2025, 6, 25), date(2025, 6, 4), 1),  # #3 repeats the date, #4 implausible year
        (date(2025, 7, 10), date(2025, 6, 12), 7),
    ]
    promise = current_promise(history)
    assert (promise.date, promise.previous, promise.source) == (
        date(2025, 7, 10),
        date(2025, 6, 25),
        "email",
    )


def test_promise_history_never_reads_the_future() -> None:
    line = facts(
        email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),
        email(2, date(2025, 6, 20), event="delay_notice", new_date=date(2025, 7, 10)),
    )
    assert [p.date for p in promise_history(line, AS_OF, DATA_END)] == [date(2025, 6, 25)]


def test_erp_due_is_used_only_from_the_export_date() -> None:
    line = facts(d_due=date(2025, 7, 3))
    assert promise_history(line, AS_OF, DATA_END) == ()
    erp = promise_history(line, DATA_END, DATA_END)
    assert [(p.date, p.source, p.known_on) for p in erp] == [(date(2025, 7, 3), "erp", DATA_END)]
    assert current_promise(()).date is None


@pytest.mark.parametrize(
    ("emails", "overrides", "as_of", "score", "expected"),
    [
        ((), {}, date(2025, 6, 3), None, "ordered"),
        ((), {}, date(2025, 6, 6), None, "awaiting_confirmation"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),), {}, AS_OF, None,
         "confirmed_on_time"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),), {}, AS_OF, 80, "at_risk"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 7, 7)),), {}, AS_OF, None,
         "confirmed_late"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 6, 20)),
          email(2, date(2025, 6, 10), event="delay_notice", new_date=date(2025, 6, 26))),
         {}, AS_OF, None, "at_risk"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 6, 13)),), {}, AS_OF, None, "overdue"),
        ((), {}, date(2025, 7, 1), None, "overdue"),
        ((email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)),
          email(2, date(2025, 6, 12), event="shipping_notice", new_date=None)),
         {}, AS_OF, None, "shipped"),
        ((), {"d_first_receipt": date(2025, 6, 12)}, AS_OF, None, "shipped"),
        ((), {"d_received": date(2025, 6, 12), "closed_flag": "S"}, AS_OF, None, "received"),
        ((), {"closed_flag": "S"}, AS_OF, None, "cancelled"),
    ],
)  # fmt: skip
def test_state_rules(
    emails: tuple[object, ...],
    overrides: dict[str, object],
    as_of: date,
    score: int | None,
    expected: str,
) -> None:
    line = facts(*emails, score=None if score is None else score / 100, **overrides)  # type: ignore[arg-type]
    assert build_view(line, as_of, DATA_END, CFG).state == expected


@pytest.mark.parametrize(
    ("emails", "received", "expected"),
    [
        ((), None, ("none", None)),
        ((email(1, ORDER, "innova_to_supplier", "purchase_order"),), None,
         ("waiting_on_supplier", ORDER)),
        ((email(1, ORDER, "innova_to_supplier", "purchase_order"),
          email(2, date(2025, 6, 4), new_date=date(2025, 6, 25))), None, ("none", None)),
        ((email(1, date(2025, 6, 4), event="anticipation", new_date=date(2025, 6, 20),
                affects="no"),), None, ("waiting_on_innova", date(2025, 6, 4))),
        ((email(1, date(2025, 6, 4), event="question_or_info"),
          email(2, date(2025, 6, 5), "innova_to_supplier", "reply")), None, ("none", None)),
        ((email(1, date(2025, 6, 4), event="question_or_info"),
          email(2, date(2025, 6, 6), event="shipping_notice")), None,
         ("waiting_on_innova", date(2025, 6, 4))),
        ((email(1, ORDER, "innova_to_supplier", "purchase_order"),), date(2025, 6, 10),
         ("closed", date(2025, 6, 10))),
    ],
)  # fmt: skip
def test_thread_state(
    emails: tuple[object, ...], received: date | None, expected: tuple[str, date | None]
) -> None:
    assert thread_state(facts(*emails), AS_OF, received) == expected  # type: ignore[arg-type]


def test_thread_state_ignores_future_mail() -> None:
    line = facts(email(1, date(2025, 6, 20), event="question_or_info"))
    assert thread_state(line, AS_OF, None) == ("none", None)


def test_risk_reasons_are_ordered_and_readable() -> None:
    line = facts(
        email(1, date(2025, 6, 4), new_date=date(2025, 6, 13)),
        email(2, date(2025, 6, 10), event="delay_notice", new_date=date(2025, 7, 7)),
        score=0.72,
        supplier_late_rate=0.4,
        supplier_received=10,
    )
    view = build_view(line, date(2025, 6, 25), DATA_END, CFG)
    assert view.state == "confirmed_late"
    assert [(r.code, r.text) for r in view.reasons] == [
        ("promise_after_need", "Promise 5 wd after need date"),
        ("promise_slipped", "Promise moved 1× (+16 wd)"),
        ("need_date_near", "Need date in 3 wd, no shipping notice"),
        ("model_score", "Model: 72% late risk at order time"),
        ("supplier_history", "Supplier late on 40% of lines"),
    ]
    assert (view.need_wd, view.gap_wd, view.risk_score) == (3, 5, 72)


def test_overdue_and_unconfirmed_reasons() -> None:
    view = build_view(facts(), date(2025, 7, 2), DATA_END, CFG)
    assert [r.code for r in view.reasons] == ["overdue", "no_confirmation"]
    assert view.reasons[0].text == "Overdue by 2 wd"


def test_received_lines_have_no_reasons() -> None:
    view = build_view(facts(d_received=date(2025, 6, 12), closed_flag="S"), AS_OF, DATA_END, CFG)
    assert view.reasons == ()


@pytest.mark.parametrize(
    ("line", "as_of", "expected"),
    [
        (facts(), date(2025, 6, 6), False),  # awaiting confirmation, need date far away
        (facts(), date(2025, 6, 20), True),  # awaiting confirmation, need date within 10 wd
        (facts(email(1, date(2025, 6, 4), new_date=date(2025, 7, 7))), AS_OF, True),
        (facts(email(1, date(2025, 6, 4), new_date=date(2025, 6, 25))), AS_OF, False),
        (facts(email(1, date(2025, 6, 4), new_date=date(2025, 6, 25)), score=0.65), AS_OF, True),
        (facts(d_first_receipt=date(2025, 6, 12)), AS_OF, False),  # shipped
        (facts(closed_flag="S"), AS_OF, False),
    ],
)
def test_is_at_risk(line: object, as_of: date, expected: bool) -> None:
    assert is_at_risk(build_view(line, as_of, DATA_END, CFG), 10, CFG) is expected  # type: ignore[arg-type]


def test_display_and_key() -> None:
    line = facts()
    assert (line.key, line.display, line.need_date) == ("2025-1-6485-1", "25/06485·1", NEED)
    assert facts(n="AB12").display == "25/AB12·1"
