"""The confirmation reply plan (`steps/s09_proposal/confirmation_plan.py`) rule by rule,
table-driven, and its templates (`confirmation_reply.py`) in both languages: what to ask, the
urgency, one `why` line per rule, and only the asks' numbers in the reply. Invented values
only."""

from datetime import date
from typing import Any

import pytest

from steps.s09_proposal.confirmation_plan import (
    ConfirmationFacts,
    DateImpact,
    LowerPrice,
    build_plan,
    draft_facts,
    lower_prices_of,
)
from steps.s09_proposal.confirmation_reply import MAX_ASKS, render


def _m(kind: str, lines: tuple[int, ...], po: str = "", conf: str = "") -> dict[str, Any]:
    return {"kind": kind, "po_line_no": list(lines), "po_value": po, "confirmed_value": conf}


DATE_1 = _m("date", (1,), "10/03/2025", "30/03/2025")
DATE_12 = _m("date", (1, 2), "10/03/2025", "30/03/2025")
QTY_SHORT = _m("quantity", (2,), "1,000", "800")
QTY_OVER = _m("quantity", (2,), "100", "120")
PRICE_UP = _m("price", (3,), "€2.50", "€2.75")
WRONG = _m("wrong_item", (4,), "ITEM-A", "ITEM-B")
MISSING = _m("missing_line", (5,), "ITEM-C")
EXTRA = _m("extra_line", (), "", "ITEM-D")
NOT_FOUND = _m("po_not_found", ())


def _impact(line: int, action: str, urgency: str = "Low", **kw: Any) -> DateImpact:
    values: dict[str, Any] = {
        "line_no": line,
        "action": action,
        "urgency": urgency,
        "prod_orders_hit": 0,
        "customer_lines_hit": 0,
        "worst_slack": None,
        "partial_qty": None,
        "partial_by": None,
        "latest_by": None,
    }
    return DateImpact(**{**values, **kw})


ACCEPT_1 = _impact(1, "accept")
ACCEPT_2 = _impact(2, "accept")
CHASE_1 = _impact(1, "chase", "Medium", prod_orders_hit=2)
LATE_1 = _impact(
    1,
    "chase_and_reconfirm_customers",
    "High",
    prod_orders_hit=3,
    customer_lines_hit=4,
    worst_slack=-6.0,
    latest_by=date(2025, 3, 20),
)
PARTIAL_1 = _impact(
    1,
    "ask_partial",
    "High",
    prod_orders_hit=1,
    customer_lines_hit=1,
    worst_slack=-2.0,
    partial_qty=40.0,
    partial_by=date(2025, 3, 18),
)
PARTIAL_2 = _impact(2, "ask_partial", "High", partial_qty=10.0, partial_by=date(2025, 3, 18))


def _facts(
    mismatches: list[dict[str, Any]],
    section: str = "mismatched",
    reason: str | None = None,
    lower: tuple[LowerPrice, ...] = (),
    po: str | None = "2025/123",
) -> ConfirmationFacts:
    return ConfirmationFacts("e-1:0", section, reason, po, tuple(mismatches), lower)


PLAN_CASES = [
    # id, section, reason, mismatches, impacts, want asks, want rules, want urgency
    (
        "date, nothing hit",
        "mismatched",
        None,
        [DATE_1],
        [ACCEPT_1],
        ["accept"],
        ["date_accept"],
        "Low",
    ),
    (
        "date, production hit",
        "mismatched",
        None,
        [DATE_1],
        [CHASE_1],
        ["keep_original_date"],
        ["date_keep"],
        "Medium",
    ),
    (
        "date, customers late",
        "mismatched",
        None,
        [DATE_1],
        [LATE_1],
        ["keep_original_date"],
        ["date_keep"],
        "High",
    ),
    (
        "date, partial",
        "mismatched",
        None,
        [DATE_1],
        [PARTIAL_1],
        ["partial_by_date"],
        ["date_partial"],
        "High",
    ),
    (
        "date, two lines, partial on one",
        "mismatched",
        None,
        [DATE_12],
        [ACCEPT_1, PARTIAL_2],
        ["keep_original_date"],
        ["date_keep"],
        "High",
    ),
    (
        "date, two lines, both fine",
        "mismatched",
        None,
        [DATE_12],
        [ACCEPT_1, ACCEPT_2],
        ["accept"],
        ["date_accept"],
        "Low",
    ),
    (
        "date, engine did not run",
        "mismatched",
        None,
        [DATE_1],
        [],
        ["keep_original_date"],
        ["date_impact_unknown"],
        "Medium",
    ),
    (
        "date, one of two lines unknown",
        "mismatched",
        None,
        [DATE_12],
        [ACCEPT_1],
        ["keep_original_date"],
        ["date_keep"],
        "Medium",
    ),
    (
        "quantity short",
        "mismatched",
        None,
        [QTY_SHORT],
        [],
        ["correct_quantity"],
        ["qty_short"],
        "Medium",
    ),
    (
        "quantity over",
        "mismatched",
        None,
        [QTY_OVER],
        [],
        ["correct_quantity"],
        ["qty_different"],
        "Medium",
    ),
    (
        "price higher",
        "mismatched",
        None,
        [PRICE_UP],
        [],
        ["correct_price"],
        ["price_higher"],
        "Medium",
    ),
    ("wrong item", "mismatched", None, [WRONG], [], ["check_lines"], ["wrong_item"], "Medium"),
    (
        "missing line",
        "mismatched",
        None,
        [MISSING],
        [],
        ["check_lines"],
        ["missing_line"],
        "Medium",
    ),
    ("extra line", "mismatched", None, [EXTRA], [], ["check_lines"], ["extra_line"], "Medium"),
    (
        "po not found",
        "mismatched",
        None,
        [NOT_FOUND],
        [],
        ["which_order"],
        ["po_not_found"],
        "Medium",
    ),
    (
        "order not told",
        "to_check",
        "po_ref_unclear",
        [],
        [],
        ["which_order"],
        ["po_ref_unclear"],
        "Medium",
    ),
    (
        "order ambiguous",
        "to_check",
        "po_ambiguous",
        [],
        [],
        ["which_order"],
        ["po_ambiguous"],
        "Medium",
    ),
    (
        "other supplier's order",
        "to_check",
        "po_other_supplier",
        [],
        [],
        ["which_order"],
        ["po_other_supplier"],
        "Medium",
    ),
    (
        "several, in reply order",
        "mismatched",
        None,
        [DATE_1, PRICE_UP, QTY_SHORT, WRONG],
        [LATE_1],
        ["check_lines", "correct_quantity", "correct_price", "keep_original_date"],
        ["wrong_item", "qty_short", "price_higher", "date_keep"],
        "High",
    ),
    (
        "accept next to a price",
        "mismatched",
        None,
        [PRICE_UP, DATE_1],
        [ACCEPT_1],
        ["correct_price", "accept"],
        ["price_higher", "date_accept"],
        "Medium",
    ),
]


@pytest.mark.parametrize(
    ("section", "reason", "mismatches", "impacts", "asks", "rules", "urgency"),
    [c[1:] for c in PLAN_CASES],
    ids=[c[0] for c in PLAN_CASES],
)
def test_plan_rules(
    section: str,
    reason: str | None,
    mismatches: list[dict[str, Any]],
    impacts: list[DateImpact],
    asks: list[str],
    rules: list[str],
    urgency: str,
) -> None:
    plan = build_plan(_facts(mismatches, section, reason), {i.line_no: i for i in impacts})
    assert plan.replyable
    assert [a.ask for a in plan.asks] == asks
    assert [w.rule for w in plan.why] == rules
    assert plan.urgency == urgency
    assert all(w.it and w.en for w in plan.why)


@pytest.mark.parametrize(
    ("section", "reason", "want"),
    [
        ("matched", None, "matched"),
        ("to_check", "values_not_in_pdf", "not_compared"),
        ("to_check", "reading_invalid_json", "not_compared"),
        ("to_check", None, "not_compared"),
    ],
)
def test_nothing_to_reply(section: str, reason: str | None, want: str) -> None:
    plan = build_plan(_facts([], section, reason), {})
    assert not plan.replyable and plan.not_replyable == want and plan.asks == ()
    with pytest.raises(ValueError, match="nothing to reply"):
        render(plan, "it")


def test_partial_and_latest_dates_come_from_the_engine() -> None:
    partial = build_plan(_facts([DATE_1]), {1: PARTIAL_1}).asks[0]
    assert (partial.partial_qty, partial.partial_by) == (40.0, date(2025, 3, 18))
    keep = build_plan(_facts([DATE_1]), {1: LATE_1}).asks[0]
    assert keep.latest_by == date(2025, 3, 20)
    same = _impact(1, "chase", "Medium", latest_by=date(2025, 3, 10))  # = the PO's own date
    assert build_plan(_facts([DATE_1]), {1: same}).asks[0].latest_by is None


def test_a_lower_price_is_a_note_not_an_ask() -> None:
    lower = LowerPrice((3,), "€2.50", "€2.25")
    plan = build_plan(_facts([QTY_SHORT], lower=(lower,)), {})
    assert [a.ask for a in plan.asks] == ["correct_quantity"]
    assert [w.rule for w in plan.why] == ["qty_short", "price_lower"]
    assert "2.25" not in str(draft_facts(plan))


def test_lower_prices_are_read_from_the_stored_checks() -> None:
    checks = [
        {
            "field": "Unit price",
            "status": "info",
            "po_line": "PO lines 1+2",
            "po_value": "€3.00",
            "confirmed_value": "€2.00",
        },
        {
            "field": "Unit price",
            "status": "mismatch",
            "po_line": "PO line 3",
            "po_value": "€1.00",
            "confirmed_value": "€2.00",
        },
        {
            "field": "Quantity",
            "status": "info",
            "po_line": "PO line 4",
            "po_value": "1",
            "confirmed_value": "1",
        },
    ]
    assert lower_prices_of(checks) == (LowerPrice((1, 2), "€3.00", "€2.00"),)


def test_the_engine_counts_stay_out_of_the_draft_facts() -> None:
    plan = build_plan(_facts([DATE_1]), {1: LATE_1})
    facts = str(draft_facts(plan))
    assert "customer" not in facts and "-6" not in facts and "prod_orders" not in facts
    assert any("4 customer lines late" in w.en for w in plan.why)


RENDER_CASES = [
    # asks of the plan, language, words the body must hold
    (
        [DATE_1],
        {1: LATE_1},
        "it",
        ["mantenere il 10/03/2025", "al più tardi, il 20/03/2025", "Riga 1"],
    ),
    (
        [DATE_1],
        {1: LATE_1},
        "en",
        ["please keep 10/03/2025", "at the latest, 20/03/2025", "Line 1"],
    ),
    ([DATE_1], {1: PARTIAL_1}, "it", ["consegna parziale di 40 pezzi entro il 18/03/2025"]),
    ([DATE_1], {1: PARTIAL_1}, "en", ["partial quantity of 40 pcs by 18/03/2025"]),
    (
        [DATE_1],
        {1: ACCEPT_1},
        "it",
        ["abbiamo ricevuto la data di consegna del 30/03/2025", "per iscritto"],
    ),
    (
        [DATE_1],
        {1: ACCEPT_1},
        "en",
        ["we have received the delivery date of 30/03/2025", "in writing"],
    ),
    ([QTY_SHORT], {}, "it", ["abbiamo ordinato 1,000 pezzi e ne avete confermati 800"]),
    ([QTY_SHORT], {}, "en", ["we ordered 1,000 pcs and you confirmed 800 pcs"]),
    ([PRICE_UP], {}, "it", ["€2.75 al pezzo", "€2.50"]),
    ([PRICE_UP], {}, "en", ["€2.75 per piece", "€2.50"]),
    ([WRONG], {}, "en", ["item ITEM-B instead of ITEM-A"]),
    ([MISSING], {}, "it", ["l'articolo ITEM-C non è nella vostra conferma"]),
    ([EXTRA], {}, "en", ["lists ITEM-D, which is not on our order"]),
    ([NOT_FOUND], {}, "it", ["numero del nostro ordine"]),
]


@pytest.mark.parametrize(("mismatches", "impacts", "lang", "words"), RENDER_CASES)
def test_render(
    mismatches: list[dict[str, Any]], impacts: dict[int, DateImpact], lang: str, words: list[str]
) -> None:
    plan = build_plan(_facts(mismatches), impacts)
    subject, body = render(plan, lang)  # type: ignore[arg-type]
    for word in words:
        assert word in body, word
    greeting = "Gentile fornitore," if lang == "it" else "Dear supplier,"
    assert body.startswith(greeting)
    if mismatches[0]["kind"] == "po_not_found":
        assert "2025/123" not in subject
    else:
        assert "2025/123" in subject and "2025/123" in body
    # internal facts never reach the supplier
    for word in ("customer", "client", "slack", "margin", "margine", "engine", "stima"):
        assert word not in body.lower()


def test_short_reply_caps_the_asks() -> None:
    many = [_m("quantity", (n,), "10", "5") for n in range(1, MAX_ASKS + 3)]
    _, body = render(build_plan(_facts(many), {}), "en")
    assert body.count("we ordered") == MAX_ASKS
    assert "Please also check the other differences" in body
