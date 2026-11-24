"""Sender → supplier map and forwarder detection learned from history (plan S4).

Synthetic sender keys and 8-digit synthetic accounts only."""

import random
from datetime import date
from typing import Any

import pytest

from steps.s03_po_line.sender_map import SenderHistory
from steps.shared.nightly.config import SenderConfig

A1, A2, A3, A4 = "90000001", "90000002", "90000003", "90000004"
D1, D2, D3, D4 = date(2025, 3, 1), date(2025, 3, 2), date(2025, 3, 3), date(2025, 3, 4)
DOMAIN = SenderConfig()  # min_links 2, min_share 0.6, forwarder 3 accounts / top share 0.5
PATTERN = SenderConfig(key="pattern", pattern=r"x(\d{4})@", account_suffix_len=4)

Evidence = list[tuple[str, date, frozenset[str]]]


def _history(evidence: Evidence, cfg: SenderConfig = DOMAIN, **kw: Any) -> SenderHistory:
    hist = SenderHistory(cfg, **kw)
    for key, sent, accounts in evidence:
        hist.add(key, sent, accounts)
    return hist


def _ev(key: str, *rows: tuple[date, frozenset[str]]) -> Evidence:
    return [(key, sent, accounts) for sent, accounts in rows]


ONE, TWO = frozenset({A1}), frozenset({A2})


@pytest.mark.parametrize(
    ("case", "evidence", "before", "expected"),
    [
        (
            "learned_after_min_links: one email is not enough",
            _ev("s.example", (D1, ONE)),
            D4,
            set(),
        ),
        (
            "learned_after_min_links: two emails map the sender",
            _ev("s.example", (D1, ONE), (D2, ONE)),
            D4,
            {A1},
        ),
        (
            "learned_after_min_links: top share below min_share maps nothing",
            _ev("s.example", (D1, ONE), (D2, TWO)),
            D4,
            set(),
        ),
        (
            "learned_after_min_links: 2 of 3 is above 0.6",
            _ev("s.example", (D1, ONE), (D2, ONE), (D3, TWO)),
            D4,
            {A1},
        ),
        (
            "nothing_before_as_of: evidence on the same day is not used",
            _ev("s.example", (D1, ONE), (D2, ONE)),
            D2,
            set(),
        ),
        (
            "nothing_before_as_of: the day after uses it",
            _ev("s.example", (D1, ONE), (D2, ONE)),
            D3,
            {A1},
        ),
        (
            "nothing_before_as_of: later evidence cannot unmap the sender",
            _ev("s.example", (D1, ONE), (D2, ONE), (D3, TWO), (D3, TWO), (D3, TWO)),
            D3,
            {A1},
        ),
        (
            "two_accounts_same_sender: every email names both",
            _ev("s.example", (D1, ONE | TWO), (D2, ONE | TWO)),
            D4,
            {A1, A2},
        ),
        (
            "two_accounts_same_sender: both above the share, one not",
            _ev("s.example", (D1, ONE | TWO), (D2, ONE | TWO), (D3, frozenset({A3}))),
            D4,
            {A1, A2},
        ),
        ("unknown sender", _ev("s.example", (D1, ONE), (D2, ONE)), D4, set()),
    ],
)
def test_learned_map(case: str, evidence: Evidence, before: date, expected: set[str]) -> None:
    key = "other.example" if case == "unknown sender" else "s.example"
    assert _history(evidence).accounts_for(key, before) == frozenset(expected), case


SPREAD = _ev("fwd.example", (D1, ONE), (D1, TWO), (D2, frozenset({A3})), (D2, frozenset({A4})))


@pytest.mark.parametrize(
    ("case", "evidence", "before", "cfg", "expected"),
    [
        ("forwarder_detected_by_spread: 4 accounts, top 1/4", SPREAD, D3, DOMAIN, True),
        ("forwarder_detected_by_spread: only what is before as_of", SPREAD, D2, DOMAIN, False),
        (
            "forwarder_detected_by_spread: a dominant account is not a forwarder",
            SPREAD + _ev("fwd.example", (D2, ONE), (D2, ONE), (D2, ONE)),
            D3,
            DOMAIN,
            False,
        ),
        (
            "forwarder_detected_by_spread: thresholds come from config",
            SPREAD,
            D3,
            SenderConfig(forwarder_min_accounts=5),
            False,
        ),
        (
            "forwarder_detected_by_spread: a single supplier is not a forwarder",
            _ev("fwd.example", (D1, ONE), (D2, ONE)),
            D3,
            DOMAIN,
            False,
        ),
        (
            "override_wins: a configured forwarder with no history",
            [],
            D3,
            SenderConfig(forwarder_overrides=("fwd.example",)),
            True,
        ),
    ],
)
def test_forwarder(
    case: str, evidence: Evidence, before: date, cfg: SenderConfig, expected: bool
) -> None:
    assert _history(evidence, cfg).is_forwarder("fwd.example", before) is expected, case


def test_a_forwarder_is_not_mapped_to_one_supplier() -> None:
    assert _history(SPREAD).accounts_for("fwd.example", D3) == frozenset()


@pytest.mark.parametrize(
    ("case", "cfg", "key", "evidence", "expected"),
    [
        (
            "override_wins: over the learned map",
            SenderConfig(supplier_overrides={"s.example": (A3,)}),
            "s.example",
            _ev("s.example", (D1, ONE), (D2, ONE)),
            {A3},
        ),
        (
            "override_wins: with no history",
            SenderConfig(supplier_overrides={"s.example": (A3, A4)}),
            "s.example",
            [],
            {A3, A4},
        ),
        (
            "override_wins: over the suffix prior",
            PATTERN.model_copy(update={"supplier_overrides": {"0001": (A3,)}}),
            "0001",
            [],
            {A3},
        ),
        ("suffix_prior_only_when_configured: prior on thin history", PATTERN, "0001", [], {A1}),
        (
            "suffix_prior_only_when_configured: one email is still thin",
            PATTERN,
            "0001",
            _ev("0001", (D1, TWO)),
            {A1},
        ),
        (
            "suffix_prior_only_when_configured: no suffix setting, no prior",
            SenderConfig(key="pattern", pattern=r"x(\d{4})@"),
            "0001",
            [],
            set(),
        ),
        (
            "suffix_prior_only_when_configured: a key of another length",
            PATTERN,
            "00001",
            [],
            set(),
        ),
        (
            "suffix_prior_only_when_configured: several accounts share the suffix",
            PATTERN,
            "0002",
            [],
            {A2, "80000002"},
        ),
        (
            "learned_beats_prior: enough history maps elsewhere",
            PATTERN,
            "0001",
            _ev("0001", (D1, TWO), (D2, TWO)),
            {A2},
        ),
        (
            "learned_beats_prior: enough history with no dominant account gives nothing",
            PATTERN,
            "0001",
            _ev("0001", (D1, TWO), (D2, frozenset({A3}))),
            set(),
        ),
    ],
)
def test_overrides_and_prior(
    case: str, cfg: SenderConfig, key: str, evidence: Evidence, expected: set[str]
) -> None:
    hist = _history(evidence, cfg, all_accounts=[A1, A2, A3, A4, "80000002"])
    assert hist.accounts_for(key, D4) == frozenset(expected), case


def test_an_email_linked_to_no_account_is_no_evidence() -> None:
    evidence = _ev("s.example", (D1, ONE), (D2, ONE), (D2, frozenset()), (D3, frozenset()))
    hist = _history(evidence, SenderConfig(min_share=1.0))
    assert hist.accounts_for("s.example", D4) == ONE


def test_deterministic_regardless_of_add_order() -> None:
    evidence = (
        _ev("s.example", (D1, ONE), (D2, ONE | TWO), (D3, TWO), (D3, ONE))
        + SPREAD
        + _ev("0001", (D2, TWO), (D1, frozenset({A3})))
    )
    keys, days = ("s.example", "fwd.example", "0001"), (D1, D2, D3, D4, date(2025, 4, 1))

    def answers(rows: Evidence) -> list[tuple[frozenset[str], bool]]:
        hist = _history(rows, PATTERN, all_accounts=[A1, A2, A3])
        return [(hist.accounts_for(k, d), hist.is_forwarder(k, d)) for k in keys for d in days]

    expected = answers(evidence)
    rng = random.Random(0)  # fixed seed: the test itself must be deterministic
    for _ in range(50):
        shuffled = list(evidence)
        rng.shuffle(shuffled)
        assert answers(shuffled) == expected
    assert answers(list(reversed(evidence))) == expected


SHARED_CFG = SenderConfig(shared_domains=("mail.example",))


@pytest.mark.parametrize(
    ("case", "key", "cfg", "learned"),
    [
        ("empty key: pooled as before", "", DOMAIN, True),
        ("shared domain listed", "mail.example", SHARED_CFG, False),
        ("shared domain listed, other case", "MAIL.example", SHARED_CFG, False),
        ("not listed: learned as before", "mail.example", DOMAIN, True),
    ],
)
def test_empty_and_shared_keys_never_learned_or_answered(
    case: str, key: str, cfg: SenderConfig, learned: bool
) -> None:
    # two emails for A1 map a sender; the spread over four accounts flags a forwarder
    mapped = _history(_ev(key, (D1, ONE), (D1, ONE)), cfg)
    spread = _history([(key, sent, accounts) for _, sent, accounts in SPREAD], cfg)
    assert mapped.ignores(key) is not learned, case
    assert mapped.accounts_for(key, D2) == (ONE if learned else frozenset()), case
    assert spread.is_forwarder(key, D3) is learned, case
