"""Linker completion (plan S5): silver's match levels, the sender's supplier as a rank, the
supplier-code item map, `open_total` and `none:already_received`. Synthetic codes only."""

from dataclasses import dataclass, field
from datetime import date

import pytest

from steps.s03_po_line.link import (
    Candidate,
    PackageIndex,
    PoLine,
    SupplierCodeMap,
    candidates,
    qty_scope,
)
from steps.shared.nightly.config import LinkingConfig

ITEM = "C100107A"
S1, S2, S3 = "90000001", "90000002", "90000003"
SENT = date(2025, 5, 10)
ORDER_KEY = ("2025", "", "123")


def _po(
    n: str,
    supplier: str,
    *,
    qty: float = 50.0,
    ordered: date = date(2025, 5, 1),
    original: date = date(2025, 6, 5),
    received: date | None = None,
    r: str = "1",
    item: str = ITEM,
) -> PoLine:
    return PoLine("2025", "", n, r, supplier, item, qty, ordered, original, received)


def _find(
    index: PackageIndex,
    *,
    order_n: int | None = None,
    quantity: float | None = None,
    sender: frozenset[str] = frozenset(),
    rule: frozenset[tuple[str, str, str]] = frozenset(),
    thread: frozenset[tuple[str, str, str]] = frozenset(),
) -> list[Candidate]:
    return candidates(
        index,
        item=ITEM,
        order_n=order_n,
        order_years="2025",
        quantity=quantity,
        old_date=None,
        sent=SENT,
        sender_accounts=sender,
        rule_keys=rule,
        thread_keys=thread,
    )


@dataclass(frozen=True)
class Case:
    name: str
    po: PoLine
    expected: tuple[str, str]  # (match_level, match_confidence) of the one candidate
    order_n: int | None = None
    quantity: float | None = None
    sender: frozenset[str] = frozenset()
    rule: frozenset[tuple[str, str, str]] = frozenset()
    thread: frozenset[tuple[str, str, str]] = frozenset()
    extra: tuple[PoLine, ...] = field(default=())


AFTER = date(2025, 5, 20)  # entered after the email, inside the candidate window
CASES = (
    Case(
        "llm_order_and_rule",
        _po("123", S3),
        ("llm_order+rule_link", "high"),
        123,
        rule=frozenset({ORDER_KEY}),
    ),
    Case("llm_order", _po("123", S3), ("llm_order", "high"), 123),
    Case("llm_order_after_email", _po("123", S3, ordered=AFTER), ("llm_order", "medium"), 123),
    Case("rule_link", _po("123", S3), ("rule_link", "medium"), rule=frozenset({ORDER_KEY})),
    Case("thread_link", _po("123", S3), ("thread_link", "high"), thread=frozenset({ORDER_KEY})),
    Case(
        "supplier_item_qty",
        _po("123", S1),
        ("supplier_item_qty", "high"),
        quantity=50.0,
        sender=frozenset({S1}),
    ),
    Case(
        "supplier_item_unique",
        _po("123", S1),
        ("supplier_item_unique", "high"),
        sender=frozenset({S1}),
    ),
    Case(
        "supplier_item_multi",
        _po("123", S1),
        ("supplier_item_multi", "medium"),
        sender=frozenset({S1}),
        extra=(_po("124", S1, original=date(2025, 6, 9)),),
    ),
    Case("item_main_supplier_unique", _po("123", S2), ("item_main_supplier_unique", "medium")),
    Case(
        "item_main_supplier_multi",
        _po("123", S2),
        ("item_main_supplier_multi", "low"),
        extra=(_po("124", S2, original=date(2025, 6, 9)),),
    ),
    Case("item_any_supplier_unique", _po("123", S3), ("item_any_supplier_unique", "medium")),
    Case(
        "item_any_supplier_multi",
        _po("123", S3),
        ("item_any_supplier_multi", "low"),
        extra=(_po("124", S3, original=date(2025, 6, 9)),),
    ),
    # after-email penalty: the level name stays, the confidence drops for the high levels
    Case(
        "rule_link_after_email",
        _po("123", S3, ordered=AFTER),
        ("rule_link", "medium"),
        rule=frozenset({ORDER_KEY}),
    ),
    Case(
        "supplier_after_email",
        _po("123", S1, ordered=AFTER),
        ("supplier_item_unique", "medium"),
        sender=frozenset({S1}),
    ),
)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_match_levels(case: Case) -> None:
    index = PackageIndex((case.po, *case.extra), {ITEM: (S2, "")})
    found = _find(
        index,
        order_n=case.order_n,
        quantity=case.quantity,
        sender=case.sender,
        rule=case.rule,
        thread=case.thread,
    )
    first = found[0]
    assert first.po == case.po
    assert (first.match_level, first.match_confidence) == case.expected
    assert first.same_supplier == (case.po.supplier in case.sender)
    assert first.rule_link_hit == bool(case.rule)
    assert first.thread_link_hit == bool(case.thread)


def test_after_email_penalty_ranks_below_every_level() -> None:
    later = _po("900", S1, ordered=AFTER)
    other = _po("123", S3)
    found = _find(PackageIndex((later, other), {ITEM: (S2, "")}), sender=frozenset({S1}))
    assert [(c.po.n, c.level, c.po_after_email) for c in found] == [
        ("123", 6, False),
        ("900", 14, True),
    ]


def test_two_suppliers_same_item_sender_picks() -> None:
    mine, theirs = _po("123", S1), _po("456", S2, original=date(2025, 6, 1))
    index = PackageIndex((theirs, mine), {ITEM: (S2, "")})
    # without the sender, the item's main supplier wins
    assert _find(index)[0].po == theirs
    found = _find(index, sender=frozenset({S1}))
    assert [(c.po, c.match_level) for c in found] == [
        (mine, "supplier_item_unique"),
        # ranks, never filters: the other supplier's line stays in the list
        (theirs, "item_main_supplier_unique"),
    ]


CATALOGUE = {ITEM: (S1, ""), "C200200B": (S1, ""), "C300300C": (S2, "")}


def test_code_map_one_item_only() -> None:
    codes = SupplierCodeMap()
    codes.learn(date(2025, 1, 5), S1, "xa-77", ITEM)
    codes.learn(date(2025, 2, 5), S1, "XA-77", ITEM)  # same item again: still one
    codes.learn(date(2025, 1, 6), S1, "XB-88", ITEM)
    codes.learn(date(2025, 1, 7), S1, "XB-88", "C200200B")  # two items: ambiguous
    index = PackageIndex((), CATALOGUE)

    def fix(
        item: str, accounts: frozenset[str], code: str | None = None
    ) -> tuple[str | None, str | None]:
        return index.fix_item(item, supplier_code=code, accounts=accounts, sent=SENT, codes=codes)

    assert fix("XA-77", frozenset({S1})) == (ITEM, "supplier_code_map")
    # the line's supplier code works too when the item field holds something else
    assert fix("ZZ", frozenset({S1}), "xa-77") == (ITEM, "supplier_code_map")
    assert fix("XB-88", frozenset({S1})) == ("XB-88", None)
    # another supplier's code is not ours to map
    assert fix("XA-77", frozenset({S2})) == ("XA-77", None)
    # a catalogue code is never remapped
    assert fix(ITEM, frozenset({S1})) == (ITEM, None)
    # no sender accounts: the map is not used
    assert fix("XA-77", frozenset()) == ("XA-77", None)


def test_code_map_ignores_later_readings() -> None:
    codes = SupplierCodeMap()
    codes.learn(SENT, S1, "XA-77", ITEM)  # same day: not earlier
    codes.learn(date(2025, 6, 1), S1, "XA-77", ITEM)
    codes.learn(date(2025, 1, 1), S1, "XC-99", "C300300C")
    codes.learn(date(2025, 7, 1), S1, "XC-99", ITEM)  # a later conflict does not undo it
    assert codes.lookup(S1, "XA-77", SENT) is None
    assert codes.lookup(S1, "XA-77", date(2025, 5, 11)) == ITEM
    assert codes.lookup(S1, "XC-99", SENT) == "C300300C"
    index = PackageIndex((), CATALOGUE)
    assert index.fix_item("XA-77", accounts=frozenset({S1}), sent=SENT, codes=codes) == (
        "XA-77",
        None,
    )


@pytest.mark.parametrize(
    ("quantity", "expected"),
    [
        (50.0, ("line", 50.0)),
        (80.0, ("po_item_total", 50.0)),  # 50 + 30 on the same order
        (120.0, ("open_total", 50.0)),  # 50 + 30 + 40 open at the same supplier
        (125.0, ("mismatch", 50.0)),
    ],
)
def test_open_total(quantity: float, expected: tuple[str, float]) -> None:
    lines = (
        _po("123", S1),
        _po("123", S1, r="2", qty=30.0),
        _po("124", S1, qty=40.0),
        # not counted: another supplier, received before the email, ordered after it
        _po("125", S2, qty=5.0),
        _po("126", S1, qty=5.0, received=date(2025, 5, 2)),
        _po("127", S1, qty=5.0, ordered=AFTER),
    )
    index = PackageIndex(lines, {ITEM: (S1, "")})
    pick = _find(index, order_n=123)[0]
    assert qty_scope(index, quantity, "in_text", pick, sent=SENT) == expected
    if expected[0] == "open_total":
        # without the email date the open total is unknown
        assert qty_scope(index, quantity, "in_text", pick) == ("mismatch", 50.0)


def test_open_total_tolerance_from_config() -> None:
    index = PackageIndex((_po("123", S1),), {}, LinkingConfig(qty_over_tolerance=0.2))
    pick = _find(index)[0]
    assert qty_scope(index, 59.0, "in_text", pick) == ("line", 59.0)
    assert qty_scope(PackageIndex((), {}), 59.0, "in_text", pick) == ("mismatch", 50.0)


@pytest.mark.parametrize(
    ("received", "sent", "expected"),
    [
        (date(2025, 5, 1), SENT, "none:already_received"),
        (date(2025, 3, 11), SENT, "none:already_received"),  # exactly 60 days before
        (date(2025, 3, 10), SENT, "none:no_open_po_line_at_email_date"),  # 61 days
        (date(2025, 5, 1), None, "none:no_open_po_line_at_email_date"),  # no date: old answer
    ],
)
def test_already_received(received: date, sent: date | None, expected: str) -> None:
    index = PackageIndex((_po("123", S1, received=received),), {ITEM: (S1, "")})
    assert _find(index) == []
    assert index.no_match_reason(ITEM, sent=sent) == expected


def test_already_received_lookback_from_config() -> None:
    cfg = LinkingConfig(already_received_lookback_days=5)
    index = PackageIndex((_po("123", S1, received=date(2025, 5, 1)),), {}, cfg)
    assert index.no_match_reason(ITEM, sent=SENT) == "none:no_open_po_line_at_email_date"


def test_candidate_window_from_config() -> None:
    late = _po("123", S1, ordered=date(2025, 5, 20))
    narrow = PackageIndex((late,), {}, LinkingConfig(candidate_window_days=5))
    assert _find(narrow) == []
    assert len(_find(PackageIndex((late,), {}))) == 1
