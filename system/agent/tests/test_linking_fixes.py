"""Linking fixes of 25 Nov (devset50 step 2): the confirmed date fallback, stale residual lines
ranked last, supplier promises labelled solicitation, the sister-line choice. Invented codes
only (the builder tests' accounts and items, example domains)."""

from dataclasses import dataclass, replace
from datetime import date

import pytest

from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.llm_v3 import V3Line
from steps.s03_po_line.delay_events import DelayEventsResult, EmailInput, build_delay_events
from steps.s03_po_line.link import PackageIndex, PoLine, candidates
from steps.s03_po_line.reading_fixes import misfiled_new_date
from steps.s03_po_line.sender_map import quoted_sender_keys
from steps.shared.nightly.config import LinkingConfig, SenderConfig
from tests.test_delay_events_builder import (
    CATALOGUE,
    DATE_TEXT,
    ITEM_X,
    ITEM_Y,
    MAPPED,
    OWN,
    PO_LINES,
    S2,
    SHARED,
    _email,
    _keys,
    _line,
    _reading,
)

SENT = date(2025, 5, 10)


def _build(
    emails: list[EmailInput],
    linking: LinkingConfig | None = None,
    sender_cfg: SenderConfig = MAPPED,
    po_lines: tuple[PoLine, ...] = PO_LINES,
) -> DelayEventsResult:
    linking = linking or LinkingConfig()
    index = PackageIndex(po_lines, CATALOGUE, linking)
    return build_delay_events(emails, index, linking, sender_cfg, own_domains=OWN)


# ---- 1. date fallback, confirmed dates only ----------------------------------------------------
@dataclass(frozen=True)
class FallbackCase:
    name: str
    line: dict[str, object]
    fallback: tuple[str | None, ...] | None
    text: str
    expected: tuple[str | None, str]  # (new_date, date_status)


FALLBACK_CASES = (
    FallbackCase(
        "split_later_confirmed",
        {"date_later": "2025-06-20", "date_now": "2025-06-12"},
        (),
        "il resto il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase(
        "split_earlier_when_later_not_in_text",
        {"date_later": "2025-06-25", "date_now": "2025-06-12"},
        (),
        "una parte il 12/06/2025",
        ("2025-06-12", "explicit"),
    ),
    FallbackCase(
        "proposed_date",
        {},
        ("2025-06-20", None),
        "consegna prevista il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase(
        "other_lines_date_after_unconfirmed_proposed",
        {},
        ("2025-06-30", "2025-06-20"),
        "consegna prevista il 20/06/2025",
        ("2025-06-20", "explicit"),
    ),
    FallbackCase("nothing_confirmed", {}, ("2025-06-30", None), "nessuna data", (None, "none")),
    FallbackCase("outside_window", {}, ("2027-06-20",), "consegna il 20/06/2027", (None, "none")),
    FallbackCase(
        "model_date_wins_even_unconfirmed",
        {"new_date": "2025-06-25"},
        ("2025-06-20",),
        "consegna prevista il 20/06/2025",
        ("2025-06-25", "not_in_text"),
    ),
    FallbackCase(
        "off", {"date_later": "2025-06-20"}, None, "il resto il 20/06/2025", (None, "none")
    ),
)


@pytest.mark.parametrize("case", FALLBACK_CASES, ids=lambda c: c.name)
def test_date_fallback(case: FallbackCase) -> None:
    line = V3Line.model_validate({"item_code": ITEM_X, **case.line})
    cleaned, _ = clean_line(1, line, SENT, case.text, fallback=case.fallback)
    got = (cleaned.new_date.isoformat() if cleaned.new_date else None, cleaned.date_status)
    assert got == case.expected
    if "new_date" not in case.line:
        assert cleaned.new_date_model is None  # a fallback date can be told apart


def test_date_fallback_in_pdf_counts() -> None:
    line = V3Line.model_validate({"item_code": ITEM_X, "date_later": "2025-06-20"})
    cleaned, _ = clean_line(1, line, SENT, "vedi allegato", "Consegna 20/06/2025", fallback=())
    assert (cleaned.new_date, cleaned.date_status) == (date(2025, 6, 20), "explicit_pdf")


@pytest.mark.parametrize(("on", "events"), [(True, 2), (False, 1)])
def test_builder_uses_the_other_lines_date(on: bool, events: int) -> None:
    # line 2 has no date of its own; line 1's date is written in the email
    reading = _reading(
        _line(order_number="500", item_code=ITEM_X),
        _line(order_number="500", item_code=ITEM_Y, new_date=None),
    )
    result = _build([_email("e1", 10, reading)], LinkingConfig(date_fallback=on))
    assert len(result.events) == events
    assert result.counts["date_fallback"] == (1 if on else 0)


def test_builder_fallback_needs_a_confirmed_date() -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X, new_date=None)).model_copy(
        update={"proposed_date": "2025-07-01"}  # not written in the email
    )
    result = _build([_email("e1", 10, reading)])
    assert result.events == []
    assert [r["date_status"] for r in result.lines] == ["none"]
    assert _keys(result.lines) == [(1, "500", "1", "line", "llm_order")]


# ---- 2. stale residual lines rank last -------------------------------------------------------
S1 = "90000001"
EMAIL_DAY = date(2025, 5, 10)


def _po(n: str, original: date, *, ordered: date = date(2024, 1, 10)) -> PoLine:
    return PoLine("2025", "", n, "1", S1, ITEM_X, 10.0, ordered, original, None)


@dataclass(frozen=True)
class StaleCase:
    name: str
    lines: tuple[PoLine, ...]
    stale_days: int
    expected_first: str  # order number ranked first


STALE_CASES = (
    # a residual 500+ days old wins without the rule (earliest original date first)
    StaleCase(
        "residual_last", (_po("100", date(2023, 12, 1)), _po("200", date(2025, 6, 1))), 180, "200"
    ),
    StaleCase("off", (_po("100", date(2023, 12, 1)), _po("200", date(2025, 6, 1))), 0, "100"),
    # 129 days old is not stale (limit 180): the earliest still wins
    StaleCase(
        "just_inside",
        (_po("100", EMAIL_DAY.replace(month=1, day=1)), _po("200", date(2025, 6, 1))),
        180,
        "100",
    ),
    StaleCase(
        "all_stale_keep_order",
        (_po("100", date(2023, 1, 1)), _po("200", date(2023, 6, 1))),
        180,
        "100",
    ),
    StaleCase(
        "threshold_setting", (_po("100", date(2025, 3, 1)), _po("200", date(2025, 6, 1))), 30, "200"
    ),
)


@pytest.mark.parametrize("case", STALE_CASES, ids=lambda c: c.name)
def test_stale_lines_rank_last(case: StaleCase) -> None:
    cfg = LinkingConfig(stale_line_days=case.stale_days)
    index = PackageIndex(case.lines, {ITEM_X: (S1, "")}, cfg)
    found = candidates(
        index,
        item=ITEM_X,
        order_n=None,
        order_years=None,
        quantity=None,
        old_date=None,
        sent=EMAIL_DAY,
        sender_accounts=frozenset({S1}),
    )
    assert [c.po.n for c in found][0] == case.expected_first
    assert [c.rank for c in found] == list(range(1, len(found) + 1))
    # the rule ranks inside a level, never across levels
    assert len({c.match_level for c in found}) == 1


def test_stale_line_still_loses_to_a_better_level() -> None:
    # an order-number hit on a stale line still ranks first
    lines = (_po("100", date(2023, 12, 1)), _po("200", date(2025, 6, 1)))
    index = PackageIndex(lines, {ITEM_X: (S1, "")}, LinkingConfig())
    found = candidates(
        index,
        item=ITEM_X,
        order_n=100,
        order_years="2025",
        quantity=None,
        old_date=None,
        sent=EMAIL_DAY,
        sender_accounts=frozenset({S1}),
    )
    assert [(c.po.n, c.match_level) for c in found][0] == ("100", "llm_order")


# ---- 3. a supplier's dated "solicitation" is a promise ----------------------------------------
@dataclass(frozen=True)
class SolicitationCase:
    name: str
    sender: str
    body: str
    keep: bool
    expected: tuple[str, ...]  # event types


SOLICITATION_CASES = (
    SolicitationCase(
        "supplier_explicit_date", "supplier-0001.example", DATE_TEXT, True, ("new_delivery_date",)
    ),
    SolicitationCase("setting_off", "supplier-0001.example", DATE_TEXT, False, ()),
    # the date is not written in the email: not confirmed, no line event at all
    SolicitationCase("date_not_written", "supplier-0001.example", "quando consegnate?", True, ()),
    # Innova's own mail asking for a date stays a solicitation (internal sender)
    SolicitationCase("own_domain", "innova.example", DATE_TEXT, True, ()),
)


@pytest.mark.parametrize("case", SOLICITATION_CASES, ids=lambda c: c.name)
def test_supplier_dated_solicitation(case: SolicitationCase) -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X), event_type="solicitation")
    email = _email("e1", 10, reading, sender=case.sender, body=case.body)
    result = _build([email], LinkingConfig(keep_supplier_dated_solicitation=case.keep))
    assert tuple(e["event_type"] for e in result.events) == case.expected
    assert result.counts["solicitation_kept"] == len(case.expected)


def test_forwarder_solicitation_is_not_kept() -> None:
    # a forwarder writes about other suppliers' orders: its question stays a question
    fwd = SenderConfig(forwarder_overrides=("supplier-0009.example",))
    reading = _reading(_line(order_number="500", item_code=ITEM_X), event_type="solicitation")
    email = _email("e1", 10, reading, sender="supplier-0009.example")
    result = _build([email], sender_cfg=fwd)
    assert result.events == []
    assert result.counts["excluded_solicitation"] + result.counts["solicitation_kept"] <= 1
    assert result.counts["solicitation_kept"] == 0


# ---- 4. sister lines: what the email knows, then medium on a tie -------------------------------
def _sister(n: str, original: date, qty: float = 10.0, r: str = "1") -> PoLine:
    return PoLine("2025", "", n, r, S1, ITEM_X, qty, date(2025, 4, 1), original, None)


SISTERS = (_sister("100", date(2025, 6, 1)), _sister("200", date(2025, 7, 1)))
SAME_ORDER = (_sister("500", date(2025, 6, 1), r="1"), _sister("500", date(2025, 7, 1), r="2"))


@dataclass(frozen=True)
class SisterCase:
    name: str
    lines: tuple[PoLine, ...]
    expected: tuple[str, str, str, bool]  # (n/r of the pick, level, confidence, sister_tie)
    quantity: float | None = None
    old_date: date | None = None
    order_n: int | None = None
    promises: dict[tuple[str, str, str, str], date] | None = None
    sister_lines: bool = True
    new_date: date | None = None
    sister_pushed: bool = True


SISTER_CASES = (
    SisterCase(
        "quantity_tells",
        (SISTERS[0], _sister("200", date(2025, 7, 1), qty=25.0)),
        ("200/1", "supplier_item_qty", "high", False),
        quantity=25.0,
    ),
    SisterCase(
        "same_quantity_tie_medium",
        SISTERS,
        ("100/1", "supplier_item_qty", "medium", True),
        quantity=10.0,
    ),
    SisterCase(
        "old_date_tells",
        SISTERS,
        ("200/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        old_date=date(2025, 7, 1),
    ),
    SisterCase(
        "last_promise_tells",
        SISTERS,
        ("100/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        old_date=date(2025, 7, 10),
        promises={("2025", "", "100", "1"): date(2025, 7, 10)},
    ),
    SisterCase(
        "setting_off",
        SISTERS,
        ("100/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        sister_lines=False,
    ),
    SisterCase(
        "setting_off_ignores_promises",
        SISTERS,
        ("200/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        old_date=date(2025, 7, 10),
        promises={("2025", "", "100", "1"): date(2025, 7, 10)},
        sister_lines=False,
    ),
    SisterCase(
        "two_lines_of_the_quoted_order",
        SAME_ORDER,
        ("500/1", "llm_order", "medium", True),
        order_n=500,
    ),
    # already medium: the tie is flagged, the confidence does not move
    SisterCase(
        "multi_level_stays_medium", SISTERS, ("100/1", "supplier_item_multi", "medium", True)
    ),
    # sister_pushed: line 100 is already promised 07-15, the new date 07-10 moves only line 200
    SisterCase(
        "pushed_line_first",
        SISTERS,
        ("200/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        new_date=date(2025, 7, 10),
        promises={("2025", "", "100", "1"): date(2025, 7, 15)},
    ),
    SisterCase(
        "pushed_setting_off",
        SISTERS,
        ("100/1", "supplier_item_qty", "medium", True),
        quantity=10.0,
        new_date=date(2025, 7, 10),
        promises={("2025", "", "100", "1"): date(2025, 7, 15)},
        sister_pushed=False,
    ),
    # the original date alone: 06-01 is before the new date 06-20, 07-01 is not
    SisterCase(
        "pushed_by_original_date",
        (_sister("100", date(2025, 7, 1)), _sister("200", date(2025, 6, 1), r="2")),
        ("200/2", "supplier_item_qty", "high", False),
        quantity=10.0,
        new_date=date(2025, 6, 20),
    ),
    # the quantity still ranks before the pushed line
    SisterCase(
        "quantity_before_pushed",
        (_sister("100", date(2025, 6, 1)), _sister("200", date(2025, 8, 1), qty=25.0)),
        ("200/1", "supplier_item_qty", "high", False),
        quantity=25.0,
        new_date=date(2025, 7, 10),
    ),
    # both pushed: nothing the email knows tells them apart, the tie stays medium
    SisterCase(
        "both_pushed_tie_medium",
        SISTERS,
        ("100/1", "supplier_item_qty", "medium", True),
        quantity=10.0,
        new_date=date(2025, 7, 20),
    ),
    # a pull-in (new date before the email's old date) pushes nothing: the old date decides
    SisterCase(
        "pull_in_not_pushed",
        SISTERS,
        ("200/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        old_date=date(2025, 7, 1),
        new_date=date(2025, 6, 20),
    ),
    # no new date: the rule says nothing
    SisterCase(
        "no_new_date", SISTERS, ("100/1", "supplier_item_qty", "medium", True), quantity=10.0
    ),
    # a stale residual (original date > 180 d before the email) is never preferred as pushed
    SisterCase(
        "stale_line_not_pushed",
        (_sister("100", date(2024, 6, 1)), _sister("200", date(2025, 8, 1))),
        ("200/1", "supplier_item_qty", "high", False),
        quantity=10.0,
        new_date=date(2025, 7, 10),
    ),
)


@pytest.mark.parametrize("case", SISTER_CASES, ids=lambda c: c.name)
def test_sister_lines(case: SisterCase) -> None:
    cfg = LinkingConfig(sister_lines=case.sister_lines, sister_pushed=case.sister_pushed)
    index = PackageIndex(case.lines, {ITEM_X: (S1, "")}, cfg)
    found = candidates(
        index,
        item=ITEM_X,
        order_n=case.order_n,
        order_years="2025",
        quantity=case.quantity,
        old_date=case.old_date,
        sent=EMAIL_DAY,
        sender_accounts=frozenset({S1}),
        promises=case.promises,
        new_date=case.new_date,
    )
    pick = found[0]
    got = (f"{pick.po.n}/{pick.po.r}", pick.match_level, pick.match_confidence, pick.sister_tie)
    assert got == case.expected
    assert not any(c.sister_tie for c in found[1:])  # only the pick carries the flag


def test_other_supplier_is_no_sister() -> None:
    # the same item at two suppliers, both main: a tie of levels, but not of one supplier
    lines = (
        _sister("100", date(2025, 6, 1)),
        replace(_sister("200", date(2025, 6, 1)), supplier="90000002"),
    )
    index = PackageIndex(lines, {ITEM_X: (S1, "90000002")}, LinkingConfig())
    found = candidates(
        index,
        item=ITEM_X,
        order_n=None,
        order_years=None,
        quantity=None,
        old_date=None,
        sent=EMAIL_DAY,
    )
    assert [c.sister_tie for c in found] == [False, False]


@pytest.mark.parametrize(("earlier_day", "pick"), [(5, "100"), (10, "200"), (None, "200")])
def test_builder_uses_earlier_promises_only(earlier_day: int | None, pick: str) -> None:
    # email 1 promises 07-10 on line 100 (order number); email 2 (day 10, 09:00) names only the
    # item with old date 07-10: line 100 when email 1 came first, else the original dates rank
    promise = _reading(_line(order_number="100", item_code=ITEM_X, new_date="2025-07-10"))
    asked = _reading(_line(item_code=ITEM_X, quantity=10.0, old_date="2025-07-10"))
    emails = [_email("e2", 10, asked, body=DATE_TEXT, hour=9)]
    if earlier_day is not None:
        # day 10 at 09:00 is the same send time: not before, so not known
        emails.append(_email("e1", earlier_day, promise, body="consegna il 10/07/2025", hour=9))
    result = _build(emails, po_lines=SISTERS)
    [line] = [r for r in result.lines if r["email_id"] == "e2"]
    assert line["n"] == pick


@pytest.mark.parametrize(("pushed", "pick"), [(True, "200"), (False, "100")])
def test_builder_prefers_the_line_the_new_date_pushes(pushed: bool, pick: str) -> None:
    # email 1 (day 5) promises 07-15 on line 100; email 2 (day 10) names only the item, with the
    # new date 07-10: that date moves line 200 (original 07-01), not line 100
    promise = _reading(_line(order_number="100", item_code=ITEM_X, new_date="2025-07-15"))
    moved = _reading(_line(item_code=ITEM_X, quantity=10.0, new_date="2025-07-10"))
    emails = [
        _email("e1", 5, promise, body="consegna il 15/07/2025"),
        _email("e2", 10, moved, body="consegna il 10/07/2025"),
    ]
    result = _build(emails, LinkingConfig(sister_pushed=pushed), po_lines=SISTERS)
    [line] = [r for r in result.lines if r["email_id"] == "e2"]
    assert line["n"] == pick


# ---- 5. misfiled dates: a supplier's new date read as the old one (27 Nov) ---------------------
@dataclass(frozen=True)
class MisfiledCase:
    name: str
    line: dict[str, object]
    event_type: str
    expected: str | None  # the moved new date, None = not moved


MISFILED_CASES = (
    MisfiledCase("future_old_date", {"old_date": "2025-06-20"}, "solicitation", "2025-06-20"),
    MisfiledCase("not_a_solicitation", {"old_date": "2025-06-20"}, "delay_notice", None),
    MisfiledCase(
        "has_a_new_date", {"old_date": "2025-06-20", "new_date": "2025-06-25"}, "solicitation", None
    ),
    MisfiledCase(
        "has_a_split", {"old_date": "2025-06-20", "date_later": "2025-06-25"}, "solicitation", None
    ),
    MisfiledCase("old_date_on_the_email_day", {"old_date": "2025-05-10"}, "solicitation", None),
    MisfiledCase("old_date_in_the_past", {"old_date": "2025-04-01"}, "solicitation", None),
    MisfiledCase("no_old_date", {}, "solicitation", None),
    MisfiledCase("unparsable", {"old_date": "end of June"}, "solicitation", None),
)


@pytest.mark.parametrize("case", MISFILED_CASES, ids=lambda c: c.name)
def test_misfiled_new_date(case: MisfiledCase) -> None:
    line = _line(item_code=ITEM_X, **{"new_date": None, **case.line})
    moved = misfiled_new_date(line, case.event_type, SENT)
    got = moved.new_date if moved is not None else None
    assert got == case.expected
    if moved is not None:
        assert moved.old_date is None


@dataclass(frozen=True)
class MisfiledBuildCase:
    name: str
    old_date: str
    body: str
    expected: tuple[str, ...]  # new dates of the events
    sender: str = "supplier-0001.example"
    on: bool = True
    promise: str | None = None  # an earlier email's promise on the line


MISFILED_BUILD_CASES = (
    # line 500/1's original date is 06-05: 06-20 is after it, the supplier's new date
    MisfiledBuildCase("moved", "2025-06-20", DATE_TEXT, ("2025-06-20",)),
    MisfiledBuildCase("setting_off", "2025-06-20", DATE_TEXT, (), on=False),
    # the date is not in the email: nothing confirms it
    MisfiledBuildCase("not_written", "2025-06-20", "quando consegnate?", ()),
    # on the original date: the current date quoted back, not a new one
    MisfiledBuildCase("same_as_original", "2025-06-05", "consegna il 05/06/2025", ()),
    MisfiledBuildCase("before_original", "2025-06-01", "consegna il 01/06/2025", ()),
    # an earlier promise (06-25) is the current one: 06-20 would pull the line in
    MisfiledBuildCase("before_last_promise", "2025-06-20", DATE_TEXT, (), promise="2025-06-25"),
    # Innova's own question stays a question
    MisfiledBuildCase("own_domain", "2025-06-20", DATE_TEXT, (), sender="innova.example"),
)


@pytest.mark.parametrize("case", MISFILED_BUILD_CASES, ids=lambda c: c.name)
def test_builder_misfiled_dates(case: MisfiledBuildCase) -> None:
    asked = _reading(
        _line(order_number="500", item_code=ITEM_X, new_date=None, old_date=case.old_date),
        event_type="solicitation",
    )
    emails = [_email("e2", 10, asked, sender=case.sender, body=case.body)]
    if case.promise is not None:
        earlier = _reading(_line(order_number="500", item_code=ITEM_X, new_date=case.promise))
        emails.append(_email("e1", 5, earlier, body="consegna il 25/06/2025"))
    result = _build(emails, LinkingConfig(misfiled_dates=case.on))
    got = tuple(e["new_date"].isoformat() for e in result.events if e["email_id"] == "e2")
    assert got == case.expected
    assert result.counts["misfiled_dates"] == len(case.expected)
    if case.expected:
        [event] = [e for e in result.events if e["email_id"] == "e2"]
        assert event["event_type"] == "new_delivery_date"  # kept as the supplier's promise


# ---- 6. every line of a delayed load (27 Nov) --------------------------------------------------
def _load_line(r: str, original: date, qty: float = 10.0, received: date | None = None) -> PoLine:
    return PoLine("2025", "", "500", r, S1, ITEM_X, qty, date(2025, 4, 1), original, received)


LOAD = (_load_line("1", date(2025, 6, 1)), _load_line("2", date(2025, 6, 3)))
SPLIT_TEXT = "15 pezzi il 12/06/2025, il resto il 20/06/2025"


@dataclass(frozen=True)
class LoadCase:
    name: str
    po_lines: tuple[PoLine, ...]
    line: dict[str, object]
    # per event, in PO line order: (r, new_date, qty_used, split_status, qty_now, qty_later)
    expected: tuple[tuple[str, str, float, str, float | None, float | None], ...]
    on: bool = True


LOAD_CASES = (
    LoadCase(
        "quantity_is_the_load",
        LOAD,
        {"quantity": 20.0},
        (
            ("1", "2025-06-20", 10.0, "none", None, None),
            ("2", "2025-06-20", 10.0, "none", None, None),
        ),
    ),
    LoadCase(
        "setting_off",
        LOAD,
        {"quantity": 20.0},
        (("1", "2025-06-20", 10.0, "none", None, None),),
        on=False,
    ),
    LoadCase(
        "quantity_is_not_the_load",
        LOAD,
        {"quantity": 15.0},
        (("1", "2025-06-20", 10.0, "none", None, None),),
    ),
    # line 2 was received before the email: not open, so 20 is not the load
    LoadCase(
        "received_line_not_in_the_load",
        (LOAD[0], _load_line("2", date(2025, 6, 3), received=date(2025, 5, 2))),
        {"quantity": 20.0},
        (("1", "2025-06-20", 10.0, "none", None, None),),
    ),
    # 15 now over two lines of 10: line 1 (earlier original) all now, line 2 splits 5 / 5
    LoadCase(
        "split_spread_over_the_load",
        LOAD,
        {
            "quantity": 20.0,
            "new_date": "2025-06-12",
            "qty_now": 15.0,
            "date_now": "2025-06-12",
            "qty_later": 5.0,
            "date_later": "2025-06-20",
        },
        (
            ("1", "2025-06-12", 10.0, "none", None, None),
            ("2", "2025-06-12", 10.0, "split", 5.0, 5.0),
        ),
    ),
    # one line of 10: 15 now cannot all be on it, it all comes now
    LoadCase(
        "single_line_split_capped",
        (LOAD[0],),
        {
            "quantity": 10.0,
            "new_date": "2025-06-12",
            "qty_now": 15.0,
            "date_now": "2025-06-12",
            "qty_later": 5.0,
            "date_later": "2025-06-20",
        },
        (("1", "2025-06-12", 10.0, "none", None, None),),
    ),
    # 4 now and 8 later on a line of 10: the later part is capped at 6
    LoadCase(
        "single_line_later_capped",
        (LOAD[0],),
        {
            "quantity": 10.0,
            "new_date": "2025-06-12",
            "qty_now": 4.0,
            "date_now": "2025-06-12",
            "qty_later": 8.0,
            "date_later": "2025-06-20",
        },
        (("1", "2025-06-12", 10.0, "split", 4.0, 6.0),),
    ),
    LoadCase(
        "single_line_split_kept_when_off",
        (LOAD[0],),
        {
            "quantity": 10.0,
            "new_date": "2025-06-12",
            "qty_now": 4.0,
            "date_now": "2025-06-12",
            "qty_later": 8.0,
            "date_later": "2025-06-20",
        },
        (("1", "2025-06-12", 10.0, "split", 4.0, 8.0),),
        on=False,
    ),
)


@pytest.mark.parametrize("case", LOAD_CASES, ids=lambda c: c.name)
def test_builder_load_lines(case: LoadCase) -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X, **case.line))
    email = _email("e1", 10, reading, body=DATE_TEXT + "\n" + SPLIT_TEXT)
    result = _build([email], LinkingConfig(load_lines=case.on), po_lines=case.po_lines)
    got = tuple(
        (
            e["r"],
            e["new_date"].isoformat(),
            e["qty_used"],
            e["split_status"],
            e["qty_now"],
            e["qty_later"],
        )
        for e in sorted(result.events, key=lambda e: e["r"])
    )
    assert got == case.expected
    if case.on:  # off: the reading's split stays as read (the last case)
        for e in result.events:
            assert e["qty_used"] <= e["po_qty"]
            assert (e["qty_now"] or 0.0) + (e["qty_later"] or 0.0) <= e["po_qty"]


# ---- 7. the quoted message's sender for mail without a supplier account (27 Nov) --------------
PATTERN = SenderConfig(key="pattern", pattern=r"VENDOR_(\d{3,5})", account_suffix_len=4)


@pytest.mark.parametrize(
    ("body", "cfg", "expected"),
    [
        (
            "ok\n\nFrom: Sales <sales@supplier-0001.example>\nconsegna",
            SenderConfig(),
            ("supplier-0001.example",),
        ),
        # Innova's own quoted block names no supplier
        ("ok\n\nFrom: Buyer <buyer@innova.example>\nquando?", SenderConfig(), ()),
        # most recent first, each key once
        (
            "ok\n\nDa: a@supplier-0002.example\nx\n\nDa: b@supplier-0001.example\ny"
            "\n\nDa: c@supplier-0002.example\nz",
            SenderConfig(),
            ("supplier-0002.example", "supplier-0001.example"),
        ),
        ("ok\n\nFrom: VENDOR_042 <x@mail.example>\nconsegna", PATTERN, ("0042",)),
        # a header with a name only gives no key; no quoted message, no key
        ("ok\n\nFrom: Sales Team\nconsegna", SenderConfig(), ()),
        ("only a new part", SenderConfig(), ()),
    ],
)
def test_quoted_sender_keys(body: str, cfg: SenderConfig, expected: tuple[str, ...]) -> None:
    assert quoted_sender_keys(body, OWN, cfg) == expected


QUOTED_FROM = DATE_TEXT + "\n\nFrom: Sales <sales@{sender}>\nSent: 9 May 2025\nritardo"


@dataclass(frozen=True)
class QuotedSenderCase:
    name: str
    sender: str  # the email's own sender
    quoted: str  # the quoted message's sender domain
    expected: tuple[str | None, str | None]  # (supplier of the pick, confidence)
    on: bool = True
    sender_cfg: SenderConfig = MAPPED


QUOTED_SENDER_CASES = (
    # Innova's reply quoting supplier 1: the shared item's line at S1, capped at medium
    QuotedSenderCase("own_reply", "innova.example", "supplier-0001.example", (S1, "medium")),
    # off: both main suppliers tie, low
    QuotedSenderCase(
        "setting_off", "innova.example", "supplier-0001.example", (S1, "low"), on=False
    ),
    # the quoted sender is unknown to the map: nothing changes
    QuotedSenderCase("unknown_quoted", "innova.example", "supplier-0007.example", (S1, "low")),
    # a mapped sender keeps its own accounts (supplier 2) whatever it quotes
    QuotedSenderCase(
        "mapped_sender_wins",
        "supplier-0002.example",
        "supplier-0001.example",
        (S2, "high"),
        sender_cfg=SenderConfig(
            supplier_overrides={"supplier-0001.example": (S1,), "supplier-0002.example": (S2,)}
        ),
    ),
    # a forwarder quoting supplier 1: ranked at S1, still a forwarder (role)
    QuotedSenderCase(
        "forwarder",
        "supplier-0009.example",
        "supplier-0001.example",
        (S1, "medium"),
        sender_cfg=SenderConfig(
            supplier_overrides={"supplier-0001.example": (S1,)},
            forwarder_overrides=("supplier-0009.example",),
        ),
    ),
)


@pytest.mark.parametrize("case", QUOTED_SENDER_CASES, ids=lambda c: c.name)
def test_builder_quoted_sender(case: QuotedSenderCase) -> None:
    reading = _reading(_line(item_code=SHARED))
    email = _email(
        "e1", 10, reading, sender=case.sender, body=QUOTED_FROM.format(sender=case.quoted)
    )
    result = _build([email], LinkingConfig(quoted_sender=case.on), sender_cfg=case.sender_cfg)
    [line] = result.lines
    assert (line["po_supplier"], line["match_confidence"]) == case.expected
    assert result.counts["quoted_sender"] == (case.expected[1] == "medium")
    if case.name == "forwarder":
        assert line["sender_role"] == "forwarder"
