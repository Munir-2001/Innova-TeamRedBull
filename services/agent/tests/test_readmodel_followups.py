"""Follow-up preview: every trigger, every guard, selection and templates."""

from dataclasses import replace
from datetime import date

import pytest

from innova_agent.readmodel import followups as fu
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import LineView, build_view
from tests.readmodel_helpers import DATA_END, ORDER, email, facts

CFG = RulesConfig()


def view(line: object, as_of: date) -> LineView:
    return build_view(line, as_of, DATA_END, CFG)  # type: ignore[arg-type]


CONFIRMED = email(1, date(2025, 6, 4), new_date=date(2025, 6, 25))


@pytest.mark.parametrize(
    ("line", "as_of", "trigger", "label", "fired_on"),
    [
        (facts(), date(2025, 6, 9), "no_confirmation", "No confirmation after 5 wd",
         date(2025, 6, 5)),
        (facts(email(1, date(2025, 6, 4), new_date=date(2025, 7, 7))), date(2025, 6, 10),
         "promise_after_need", "Promise 5 wd after need date", date(2025, 6, 4)),
        (facts(CONFIRMED, email(2, date(2025, 6, 9), "innova_to_supplier", "status_request")),
         date(2025, 6, 12), "no_reply", "No reply for 3 wd · reminder 1", date(2025, 6, 11)),
        (facts(CONFIRMED), date(2025, 6, 24), "need_date_near",
         "Need date in 4 wd, no shipping notice", date(2025, 6, 23)),
        (facts(CONFIRMED, score=0.75), date(2025, 6, 10), "high_risk_confirmed",
         "High risk (75%) although confirmed", date(2025, 6, 4)),
        (facts(CONFIRMED), date(2025, 7, 7), "overdue_no_news",
         "Overdue 8 wd, no news for 33 days", date(2025, 6, 26)),
    ],
)  # fmt: skip
def test_each_trigger(line: object, as_of: date, trigger: str, label: str, fired_on: date) -> None:
    candidate = fu.evaluate(view(line, as_of), CFG)
    assert candidate is not None
    assert (candidate.trigger, candidate.label, candidate.fired_on) == (trigger, label, fired_on)


@pytest.mark.parametrize(
    ("line", "as_of"),
    [
        (facts(), date(2025, 6, 4)),  # too early for no_confirmation
        (facts(CONFIRMED), date(2025, 6, 10)),  # confirmed on time, nothing due
        (facts(CONFIRMED, d_first_receipt=date(2025, 6, 9)), date(2025, 6, 26)),  # shipped
        (facts(supplier="19013047"), date(2025, 6, 20)),  # do-not-chase
        (facts(CONFIRMED, email(2, date(2025, 7, 2), event="other", affects="no")),
         date(2025, 7, 4)),  # overdue, but the supplier wrote 2 days ago
    ],
)  # fmt: skip
def test_guards_and_quiet_lines(line: object, as_of: date) -> None:
    assert fu.evaluate(view(line, as_of), CFG) is None


def test_overdue_beats_other_triggers() -> None:
    line = facts(email(1, date(2025, 6, 4), new_date=date(2025, 7, 7)))
    candidate = fu.evaluate(view(line, date(2025, 7, 21)), CFG)
    assert candidate is not None and candidate.trigger == "overdue_no_news"


def test_select_caps_per_supplier_and_orders_by_priority() -> None:
    late = facts(email(1, date(2025, 6, 4), new_date=date(2025, 7, 7)))
    views = [view(replace(late, r=str(i)), date(2025, 6, 10)) for i in range(5)]
    views.append(view(replace(facts(), supplier="19010218", r="9"), date(2025, 6, 10)))
    chosen = fu.select(views, CFG)
    by_supplier = [c.view.facts.supplier for c in chosen]
    assert by_supplier.count("19011374") == CFG.max_per_supplier_week
    assert [c.trigger for c in chosen][-1] == "no_confirmation"


@pytest.mark.parametrize("language", ["it", "en"])
@pytest.mark.parametrize("trigger", fu.PRIORITY)
def test_templates_only_carry_data_facts(trigger: fu.Trigger, language: fu.Language) -> None:
    line = view(facts(CONFIRMED), date(2025, 6, 10))
    subject, body = fu.render(line, trigger, language)
    assert "25/06485" in subject and "25/06485" in body
    assert "CMP-1000" in body and "50" in body
    need = "30/06/2025" if language == "it" else "30 Jun 2025"
    assert need in body
    assert ("Buongiorno" if language == "it" else "Hello") in body
    assert "{" not in body and "}" not in body


def test_facts_and_language() -> None:
    line = view(facts(CONFIRMED), date(2025, 6, 10))
    assert fu.facts_of(line) == {
        "po": "25/06485",
        "line": "1",
        "item": "CMP-1000",
        "qty": 50.0,
        "need_date": "2025-06-30",
        "last_promise": "2025-06-25",
    }
    assert fu.language_for("1901") == "it" and fu.language_for("1902") == "en"
    assert "30/06/2025" in fu.suggested_reply(line, "it")
    assert "30 Jun 2025" in fu.suggested_reply(line, "en")


def test_no_promise_renders_a_dash() -> None:
    line = view(facts(), date(2025, 6, 10))
    assert "—" in fu.render(line, "high_risk_confirmed", "en")[1]
    assert line.facts.d_order == ORDER
