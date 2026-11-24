"""Rule links: PO numbers quoted in the email text (plan S3). Synthetic codes only."""

import time
from dataclasses import dataclass
from datetime import date

import pytest

from steps.s03_po_line import rules
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.s03_po_line.rules import Mode, RuleLink, rule_links
from steps.shared.nightly.config import LinkingConfig

S1, S2 = "90000001", "90000002"
CFG = LinkingConfig()


def _po(
    n: str,
    *,
    a: str = "2025",
    s: str = "",
    supplier: str = S1,
    ordered: date | None = date(2025, 3, 3),
    original: date | None = date(2025, 4, 1),
    received: date | None = None,
    due: date | None = None,
) -> PoLine:
    return PoLine(a, s, n, "1", supplier, "C100107A", 10.0, ordered, original, received, due)


@dataclass(frozen=True)
class Case:
    name: str
    lines: tuple[PoLine, ...]
    text: str
    sent: date
    expected: tuple[tuple[str, str, str, str, str], ...]
    accounts: frozenset[str] | None = None
    is_forwarder: bool = False
    mode: Mode = "strict"


TWO_SERIES = (_po("4321"), _po("4321", s="B", supplier=S2))
OLD = {"a": "2024", "ordered": date(2024, 6, 3), "original": date(2024, 7, 1)}
PUSHED_OUT = (_po("4321", **OLD, due=date(2025, 2, 1)),)
RECEIVED_LATER = (_po("4321", **OLD, received=date(2025, 2, 1)),)
# received in July 2024, with a final d_due far ahead that strict must never read
CLOSED_EARLY = (_po("4321", **OLD, received=date(2024, 7, 5), due=date(2025, 6, 1)),)
MARCH = date(2025, 3, 10)

CASES = (
    Case(
        "number_and_date_hit",
        (_po("4321"),),
        "Conferma ordine n. 4321 del 04/03/2025",
        MARCH,
        (("2025", "", "4321", "order_number_date", "high"),),
    ),
    Case(
        # 7 days off the order date: R1 refuses it, the order word + number still finds it
        "date_outside_tolerance",
        (_po("4321"),),
        "order 4321 dated 10/03/2025",
        MARCH,
        (("2025", "", "4321", "order_word_number", "medium"),),
    ),
    Case(
        # a 2-digit number is too short for the order word rule: nothing links
        "date_outside_tolerance_no_other_rule",
        (_po("12"),),
        "order 12 of 10/03/2025",
        MARCH,
        (),
    ),
    Case(
        "yy_n_is_a_date_ignored",
        (_po("12"),),
        "consegna prevista il 25/12/2025",
        MARCH,
        (),
    ),
    Case(
        "yy_n_unique_by_sender_accounts",
        TWO_SERIES,
        "rif. 25/4321",
        MARCH,
        (("2025", "", "4321", "po_yy_format", "high"),),
        accounts=frozenset({S1}),
    ),
    Case("yy_n_ambiguous_without_accounts", TWO_SERIES, "rif. 25/4321", MARCH, ()),
    Case(
        "yy_n_unique_without_accounts",
        (_po("4321"),),
        "rif. 25/4321",
        MARCH,
        (("2025", "", "4321", "po_yy_format", "medium"),),
    ),
    Case(
        # the forwarder's accounts are ignored: two orders 4321 → no link
        "forwarder_needs_unique_po",
        TWO_SERIES,
        "order 4321",
        MARCH,
        (),
        accounts=frozenset({S1}),
        is_forwarder=True,
    ),
    Case(
        "forwarder_unique_po_low",
        (_po("4321"),),
        "order 4321",
        MARCH,
        (("2025", "", "4321", "order_word_number", "low"),),
        accounts=frozenset({S2}),
        is_forwarder=True,
    ),
    Case(
        # same supplier, years sent and sent-1: the one ordered closest to the email, low
        "word_number_ambiguous_low",
        (
            _po("4321"),
            _po("4321", a="2024", ordered=date(2024, 11, 4), original=date(2025, 2, 1)),
        ),
        "PO 4321",
        MARCH,
        (("2025", "", "4321", "order_word_number", "low"),),
        accounts=frozenset({S1}),
    ),
    Case(
        "word_number_other_supplier_no_link",
        (_po("4321", supplier=S2),),
        "order 4321",
        MARCH,
        (),
        accounts=frozenset({S1}),
    ),
    Case(
        # ordered 11 days after the email (window: 7)
        "po_outside_window",
        (_po("4321"),),
        "order 4321",
        date(2025, 2, 20),
        (),
    ),
    Case(
        # still open at the email, 6 months past d_original: the most overdue lines must link;
        # strict gets there from the send date, never from the final d_due
        "open_overdue_line_in_window",
        PUSHED_OUT,
        "order 4321",
        date(2025, 1, 15),
        (("2024", "", "4321", "order_word_number", "medium"),),
    ),
    Case(
        # received long before the email: closed, outside the window (the after-side limit)
        "closed_long_before_email_outside",
        CLOSED_EARLY,
        "order 4321",
        date(2025, 1, 15),
        (),
    ),
    Case(
        "silver_reads_final_due",
        PUSHED_OUT,
        "order 4321",
        date(2025, 1, 15),
        (("2024", "", "4321", "order_word_number", "medium"),),
        mode="silver",
    ),
    Case(
        # received after the email: strict does not know that yet, the line is open at `sent`
        "strict_open_when_received_later",
        RECEIVED_LATER,
        "order 4321",
        date(2025, 1, 15),
        (("2024", "", "4321", "order_word_number", "medium"),),
    ),
    Case(
        "silver_reads_later_receipt",
        RECEIVED_LATER,
        "order 4321",
        date(2025, 1, 15),
        (("2024", "", "4321", "order_word_number", "medium"),),
        mode="silver",
    ),
    Case(
        # a year outside any fixed range still reads, since the years come from the package
        "years_from_package",
        (_po("4321", a="2019", ordered=date(2019, 3, 1), original=date(2019, 4, 1)),),
        "rif. 19/4321",
        date(2019, 3, 10),
        (("2019", "", "4321", "po_yy_format", "medium"),),
    ),
    Case(
        "year_not_in_package_ignored",
        (_po("4321"),),
        "rif. 24/4321",
        MARCH,
        (),
    ),
)


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_rule_links(case: Case) -> None:
    index = PackageIndex(case.lines, {})
    got = rule_links(
        case.text, case.sent, case.accounts, case.is_forwarder, index, CFG, mode=case.mode
    )
    assert got == [RuleLink(*e) for e in case.expected]


def test_scan_memo_gives_the_same_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pattern matches are memoised per (text head, package years): every case gives the
    same links from an empty memo, from a full one, and with a memo that keeps being cleared."""

    def run_all() -> list[list[RuleLink]]:
        return [
            rule_links(
                c.text, c.sent, c.accounts, c.is_forwarder, PackageIndex(c.lines, {}), CFG,
                mode=c.mode,
            )
            for c in CASES
        ]  # fmt: skip

    rules._scans.clear()
    cold = run_all()
    assert rules._scans
    assert run_all() == cold  # from the memo
    monkeypatch.setattr(rules, "SCAN_MEMO_SIZE", 1)
    rules._scans.clear()
    assert run_all() == cold  # cleared on every new text
    assert len(rules._scans) == 1


def test_scan_memo_is_keyed_by_the_package_years() -> None:
    text = "rif. 24/4321"
    in_2024 = PackageIndex((_po("4321", a="2024"),), {})
    in_2025 = PackageIndex((_po("4321"),), {})
    assert rule_links(text, MARCH, None, False, in_2025, CFG) == []
    assert rule_links(text, MARCH, None, False, in_2024, CFG) == [
        RuleLink("2024", "", "4321", "po_yy_format", "medium")
    ]
    assert rule_links(text, MARCH, None, False, in_2025, CFG) == []


def test_window_follows_config() -> None:
    index = PackageIndex((_po("4321"),), {})
    wide = LinkingConfig(rule_window_before_days=15)
    sent = date(2025, 2, 20)
    assert rule_links("order 4321", sent, None, False, index, CFG) == []
    assert rule_links("order 4321", sent, None, False, index, wide) == [
        RuleLink("2025", "", "4321", "order_word_number", "medium")
    ]


def test_by_order_groups_series_and_skips_non_numbers() -> None:
    index = PackageIndex((*TWO_SERIES, _po("X1")), {})
    assert set(index.by_order) == {("2025", 4321)}
    assert len(index.by_order[("2025", 4321)]) == 2


# ---- whitespace: the same links, no stall (audit 2, findings 3 and 11) ---------------------------
NUMBER_DATE = ("2025", "", "4321", "order_number_date", "high")
WORD_NUMBER = ("2025", "", "4321", "order_word_number", "medium")
YY_N = ("2025", "", "4321", "po_yy_format", "medium")


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("Conferma ordine{w}n.{w}4321{w}del{w}04/03/2025", NUMBER_DATE),
        ("ordine{w}4321", WORD_NUMBER),
        ("rif.{w}25{w}/{w}4321", YY_N),
    ],
    ids=["number_date", "word_number", "yy_n"],
)
@pytest.mark.parametrize("gap", [" ", "  ", "\t", "\n", "\r\n", " \n\t ", "\n" * 40], ids=repr)
def test_whitespace_runs_give_the_same_links(
    template: str, expected: tuple[str, ...], gap: str
) -> None:
    index = PackageIndex((_po("4321"),), {})
    got = rule_links(template.format(w=gap), MARCH, None, False, index, CFG)
    assert got == [RuleLink(*expected)]


@pytest.mark.parametrize("char", [" ", "\t", "\n"], ids=repr)
def test_long_whitespace_after_an_order_word_does_not_stall(char: str) -> None:
    # 8,000 = rule_text_chars: before the fix 1,600 characters took about 17 s
    index = PackageIndex((_po("4321"),), {})
    text = "ordine n." + char * 8000 + "4321"
    started = time.perf_counter()
    rule_links(text, MARCH, None, False, index, CFG)
    assert time.perf_counter() - started < 2.0


def test_package_years_are_computed_once_on_the_index() -> None:
    index = PackageIndex((_po("4321"), _po("4322", a="2024"), _po("4323", a="X")), {})
    assert index.years == frozenset({2024, 2025})


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("C100107A", ("C100107A", None)),  # known: unchanged
        ("C100107A-REV2", ("C100107A", "catalogue_prefix")),
        ("C1001", ("C1001", None)),  # too short to extend
        ("C100108", ("C100108A", "unique_extension")),
        ("C100109", ("C100109", None)),  # two extensions: no fix
        ("ZZZ9999999", ("ZZZ9999999", None)),
        (None, (None, None)),
    ],
)
def test_fix_item_memo_gives_the_same_answers(
    code: str | None, expected: tuple[str | None, str | None]
) -> None:
    catalogue = {c: (S1, "") for c in ("C100107A", "C100108A", "C100109A", "C100109B")}
    memoised = PackageIndex((), catalogue)
    for _ in range(3):  # the first call fills the memo, the next ones read it
        assert memoised.fix_item(code) == expected
    assert PackageIndex((), catalogue).fix_item(code) == expected
