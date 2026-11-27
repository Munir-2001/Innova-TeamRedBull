"""The delay-event builder (plan S6): order-level events, excluded types, thread links only to
earlier emails, the sender's role and supplier learned in send order, and the contract shape of
the rows. Invented codes only (example sender domains, 9000000x accounts)."""

import random
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

import pyarrow as pa
import pytest

from steps.s01_email_in.attachments import PdfText, own_pdf_text
from steps.s02_delay_event.llm_v3 import V3Line, V3Reading
from steps.s03_po_line.delay_events import (
    EVENT_COLUMNS,
    DelayEventsResult,
    EmailInput,
    build_delay_events,
)
from steps.s03_po_line.link import PackageIndex, PoLine
from steps.shared.contract import schema as cs
from steps.shared.engine.keys import event_key_of
from steps.shared.nightly.config import LinkingConfig, SenderConfig

S1, S2, S3 = "90000001", "90000002", "90000003"
ITEM_X, ITEM_Y, ITEM_Z, ITEM_W = "C100107A", "C100108A", "C100109A", "C100110A"
SHARED = "C100200B"  # bought from S1 and S2
ORDERED = date(2025, 3, 3)
ORIGINAL = date(2025, 6, 5)
NEW_DATE = "2025-06-20"
DATE_TEXT = "consegna prevista il 20/06/2025"
OWN = frozenset({"innova.example"})
LINKING = LinkingConfig()
QUOTE_500 = "Rif. ordine n. 500 del 03/03/2025"


def _po(n: str, r: str, item: str, supplier: str = S1, *, received: date | None = None) -> PoLine:
    return PoLine("2025", "", n, r, supplier, item, 10.0, ORDERED, ORIGINAL, received)


# order 500 (S1): two open lines; order 700 (S1): a blanket order with four open lines;
# the shared item is open on order 500 (S1) and order 600 (S2)
PO_LINES = (
    _po("500", "1", ITEM_X),
    _po("500", "2", ITEM_Y),
    _po("500", "3", SHARED),
    _po("600", "1", SHARED, S2),
    *(_po("700", str(r), item) for r, item in enumerate((ITEM_X, ITEM_Y, ITEM_Z, ITEM_W), 1)),
    _po("800", "1", ITEM_Z, S3),
)
CATALOGUE = {
    ITEM_X: (S1, ""),
    ITEM_Y: (S1, ""),
    ITEM_Z: (S3, ""),
    ITEM_W: (S1, ""),
    SHARED: (S1, S2),  # both main suppliers: without the sender, the pick is low
}
INDEX = PackageIndex(PO_LINES, CATALOGUE, LINKING)


def _line(**fields: object) -> V3Line:
    base: dict[str, object] = {"new_date": NEW_DATE, "date_kind": "arrival"}
    return V3Line.model_validate({**base, **fields})


def _reading(
    *lines: V3Line, event_type: str = "new_delivery_date", role: str = "supplier"
) -> V3Reading:
    return V3Reading.model_validate(
        {
            "event_type": event_type,
            "sender_role": role,
            "affects_delivery": True,
            "reason_category": "production_capacity",
            "reason_summary": "synthetic",
            "order_numbers": [],
            "supplier_refs": [],
            "lines": [line.model_dump() for line in lines],
            "proposed_date": None,
            "confidence": "high",
        }
    )


def _email(
    email_id: str,
    day: int,
    reading: V3Reading | None = None,
    *,
    sender: str = "supplier-0001.example",
    body: str = DATE_TEXT,
    thread: str | None = None,
    in_reply_to: str = "",
    hour: int = 9,
) -> EmailInput:
    return EmailInput(
        email_id=email_id,
        sent_at=datetime(2025, 5, day, hour, tzinfo=UTC),
        thread_id=thread or f"t-{email_id}",
        in_reply_to=in_reply_to,
        sender_key=sender,
        sender_domain=sender,
        subject="Ordine",
        body=body,
        reading=reading,
    )


def _build(emails: list[EmailInput], sender_cfg: SenderConfig | None = None) -> DelayEventsResult:
    return build_delay_events(emails, INDEX, LINKING, sender_cfg or SenderConfig(), own_domains=OWN)


MAPPED = SenderConfig(supplier_overrides={"supplier-0001.example": (S1,)})


def _keys(rows: list[dict[str, object]]) -> list[tuple[object, ...]]:
    return [(r["line_no"], r["n"], r["r"], r["event_scope"], r["match_level"]) for r in rows]


# ---- order-level events --------------------------------------------------------------------------
@dataclass(frozen=True)
class OrderCase:
    name: str
    body: str
    sender_cfg: SenderConfig
    order_number: str | None
    expected_level: str


ORDER_CASES = (
    # the LLM's order number at the sender's supplier
    OrderCase("llm_order_at_sender", DATE_TEXT, MAPPED, "500", "order_level_llm"),
    # unknown sender: the email's own rule link (number + date) carries the order
    OrderCase(
        "rule_link_unknown_sender",
        QUOTE_500 + "\n" + DATE_TEXT,
        SenderConfig(),
        None,
        "order_level_rule",
    ),
)


@pytest.mark.parametrize("case", ORDER_CASES, ids=lambda c: c.name)
def test_order_event_fans_out(case: OrderCase) -> None:
    reading = _reading(_line(order_number=case.order_number, item_code=None))
    result = _build([_email("e1", 10, reading, body=case.body)], case.sender_cfg)
    # every open line of order 500, one event each, scope order, quantity of the PO line
    assert _keys(result.events) == [
        (1, "500", "1", "order", case.expected_level),
        (1, "500", "2", "order", case.expected_level),
        (1, "500", "3", "order", case.expected_level),
    ]
    assert {(e["match_confidence"], e["qty_scope"], e["qty_used"]) for e in result.events} == {
        ("medium", "order_line", 10.0)
    }
    assert all(e["n_candidates"] == 3 for e in result.events)


def test_blanket_order_low() -> None:
    # order 700 has four open lines (> max_open_lines_order_event = 3): kept as low, no event
    reading = _reading(_line(order_number="700", item_code=None))
    result = _build([_email("e1", 10, reading)], MAPPED)
    assert result.events == []
    assert [(r["n"], r["match_confidence"]) for r in result.order_events] == [("700", "low")] * 4
    assert result.counts["order_level:order_level_llm:low"] == 1


def test_too_many_quoted_orders_give_no_rule_order_event() -> None:
    quotes = " ".join(f"ordine n. {n} del 03/03/2025" for n in ("500", "600", "700", "800"))
    reading = _reading(_line(item_code=None))
    result = _build([_email("e1", 10, reading, body=quotes + "\n" + DATE_TEXT)])
    assert result.order_events == []


def test_line_event_wins_over_order_event() -> None:
    # line 1 names the item of 500/1; line 2 only the order: the order event skips 500/1
    reading = _reading(
        _line(order_number="500", item_code=ITEM_X),
        _line(order_number="500", item_code=None),
    )
    result = _build([_email("e1", 10, reading)], MAPPED)
    assert _keys(result.events) == [
        (1, "500", "1", "line", "llm_order"),
        (2, "500", "2", "order", "order_level_llm"),
        (2, "500", "3", "order", "order_level_llm"),
    ]


ITEM_V = "C100111A"  # in the catalogue, no PO line at all
UNKNOWN_ITEM = "ZZZ9999999"  # not in the catalogue, no prefix or extension


@pytest.mark.parametrize(
    "line_item",
    [UNKNOWN_ITEM, None, ITEM_V],
    ids=["unknown_item", "no_item", "known_item_no_open_line"],
)
def test_order_event_rows_carry_the_po_line_item(line_item: str | None) -> None:
    # audit 2 finding 1: the engine reads `item` first, so a fan-out row must name its own PO
    # line's part, never the email line's
    index = PackageIndex(PO_LINES, {**CATALOGUE, ITEM_V: (S1, "")}, LINKING)
    reading = _reading(_line(order_number="500", item_code=line_item))
    result = build_delay_events(
        [_email("e1", 10, reading)], index, LINKING, MAPPED, own_domains=OWN
    )
    assert [(e["r"], e["item"], e["item_raw"]) for e in result.events] == [
        ("1", ITEM_X, line_item),
        ("2", ITEM_Y, line_item),
        ("3", SHARED, line_item),
    ]
    assert [(r["r"], r["item"]) for r in result.order_events] == [
        ("1", ITEM_X),
        ("2", ITEM_Y),
        ("3", SHARED),
    ]
    # the key is the (email, line, PO line): the item does not enter it
    key_fields = ("email_id", "line_no", "event_scope", "a", "s", "n", "r")
    assert [event_key_of(e) for e in result.events] == [
        event_key_of({k: e[k] for k in key_fields}) for e in result.events
    ]
    assert [event_key_of(e) for e in result.events] == [
        event_key_of(
            {
                "email_id": "e1",
                "line_no": 1,
                "event_scope": "order",
                "a": "2025",
                "s": "",
                "n": "500",
                "r": r,
            }
        )
        for r in ("1", "2", "3")
    ]


def test_order_event_needs_a_confirmed_date() -> None:
    reading = _reading(_line(order_number="500", item_code=None))
    result = _build([_email("e1", 10, reading, body="nessuna data")], MAPPED)
    assert result.order_events == []


# ---- dates confirmed in the email's own PDF ------------------------------------------------------
@pytest.mark.parametrize(
    ("body", "pdfs", "line_status", "event_status"),
    [
        (DATE_TEXT, (), "explicit", "explicit"),
        ("vedi allegato", (PdfText("conf.pdf", 1, "ok", DATE_TEXT),), "explicit_pdf", "explicit"),
        (
            "vedi allegato",
            (PdfText("fwd.pdf", 1, "ok", DATE_TEXT, origin="forwarded"),),
            "not_in_text",
            None,
        ),
    ],
    ids=["in_body", "only_in_own_pdf", "only_in_forwarded_pdf"],
)
def test_pdf_dates_confirm_only_from_own_pdfs(
    body: str, pdfs: tuple[PdfText, ...], line_status: str, event_status: str | None
) -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X))
    email = replace(_email("e1", 10, reading, body=body), pdf_text=own_pdf_text(pdfs))
    result = _build([email], MAPPED)
    # the line rows keep the detail; Part A's rows say `explicit`, which it lists
    assert [r["date_status"] for r in result.lines] == [line_status]
    assert [e["date_status"] for e in result.events] == ([event_status] if event_status else [])
    assert all(e["date_status"] in cs.DELAY_EVENTS.enums["date_status"] for e in result.events)


# ---- excluded event types ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("event_type", "count_key"),
    [
        ("solicitation", "excluded_solicitation"),  # solicitation_never_an_event
        ("invoice_admin", "excluded_unknown_type"),  # unknown_type_dropped (not in Part A)
    ],
)
def test_excluded_types_never_events(event_type: str, count_key: str) -> None:
    reading = _reading(_line(order_number="500", item_code=ITEM_X), event_type=event_type)
    # a supplier's dated solicitation is kept by default (test_linking_fixes.py): off here
    linking = LinkingConfig(keep_supplier_dated_solicitation=False)
    result = build_delay_events(
        [_email("e1", 10, reading)],
        PackageIndex(PO_LINES, CATALOGUE, linking),
        linking,
        MAPPED,
        own_domains=OWN,
    )
    assert result.events == []
    assert result.counts[count_key] == 1
    # the line is still linked and kept for the store and the replay
    assert [(r["n"], r["usable"]) for r in result.lines] == [("500", True)]


def test_late_confirmation_is_an_event() -> None:
    # an order confirmation with a date after the promise is a real delay the supplier does
    # not call one: it stays an event
    reading = _reading(_line(order_number="500", item_code=ITEM_X), event_type="order_confirmation")
    result = _build([_email("e1", 10, reading)], MAPPED)
    [event] = result.events
    assert event["event_type"] == "order_confirmation"
    assert event["slip_days_vs_original"] == (date.fromisoformat(NEW_DATE) - ORIGINAL).days > 0


# ---- thread links --------------------------------------------------------------------------------
@dataclass(frozen=True)
class ThreadCase:
    name: str
    quote_day: int
    quote_hour: int
    same_thread: bool
    reply: bool
    expected: tuple[str, str] | None  # (n, match_level) of the event; None: no event


THREAD_CASES = (
    ThreadCase("earlier_same_thread", 9, 9, True, False, ("500", "thread_link")),
    ThreadCase("earlier_parent_other_thread", 9, 9, False, True, ("500", "thread_link")),
    ThreadCase("later_same_thread", 11, 9, True, False, None),
    ThreadCase("same_time_same_thread", 10, 9, True, False, None),
    ThreadCase("earlier_unrelated_thread", 9, 9, False, False, None),
)


@pytest.mark.parametrize("case", THREAD_CASES, ids=lambda c: c.name)
def test_thread_link_only_to_earlier_email(case: ThreadCase) -> None:
    # Innova's own mail quotes order 500 (no reading); the supplier's later line names only the
    # shared item, open at two suppliers: only the thread tells which order
    quote = _email(
        "a-quote",
        case.quote_day,
        sender="innova.example",
        body=QUOTE_500,
        thread="T1",
        hour=case.quote_hour,
    )
    answer = _email(
        "b-answer",
        10,
        _reading(_line(item_code=SHARED)),
        sender="supplier-0009.example",
        thread="T1" if case.same_thread else "T2",
        in_reply_to="a-quote" if case.reply else "",
    )
    result = _build([quote, answer])
    got = [(e["n"], e["match_level"]) for e in result.events]
    assert got == ([case.expected] if case.expected else [])
    if case.expected is None:
        assert result.lines[0]["match_level"] == "item_main_supplier_multi"


def test_thread_inheritance_gives_an_order_event() -> None:
    # silver's R5: a reply without its own order quote inherits the thread's order
    quote = _email("a", 9, sender="innova.example", body=QUOTE_500, thread="T1")
    answer = _email("b", 10, _reading(_line(item_code=None)), thread="T1")
    result = _build([quote, answer])
    assert {(e["n"], e["match_level"]) for e in result.events} == {("500", "order_level_rule")}


# ---- sender --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("sender", "llm_role", "expected"),
    [
        ("innova.example", "supplier", "internal"),
        ("spedizioni_0042.example", "supplier", "forwarder"),
        ("supplier-0001.example", "marketing", "supplier"),
        ("supplier-0001.example", "forwarder", "supplier"),
    ],
)
def test_sender_role_from_sender_not_llm(sender: str, llm_role: str, expected: str) -> None:
    cfg = SenderConfig(forwarder_overrides=("spedizioni_0042.example",))
    reading = _reading(_line(order_number="500", item_code=ITEM_X), role=llm_role)
    result = _build([_email("e1", 10, reading, sender=sender)], cfg)
    [event] = result.events
    assert event["sender_role"] == expected
    assert event["selection_reason"] is None
    assert result.lines[0]["llm_sender_role"] == llm_role


def _teacher(email_id: str, day: int, sender: str) -> EmailInput:
    # quoted by number + date: links without using the sender's supplier, so it teaches it
    return _email(email_id, day, sender=sender, body=QUOTE_500)


@pytest.mark.parametrize(
    ("teachers", "expected"),
    [
        (2, [("500", "supplier_item_unique", "high")]),  # min_links = 2 reached
        (1, []),  # not enough history: the shared item stays low, no event
        (0, []),
    ],
)
def test_sender_learned_then_used(teachers: int, expected: list[tuple[str, str, str]]) -> None:
    sender = "supplier-0001.example"
    emails = [_teacher(f"t{k}", 1 + k, sender) for k in range(teachers)]
    emails.append(_email("late", 10, _reading(_line(item_code=SHARED)), sender=sender))
    result = _build(emails)
    got = [(e["n"], e["match_level"], e["match_confidence"]) for e in result.events]
    assert got == expected


def test_sender_learned_only_from_earlier_days() -> None:
    # the teaching emails are sent after the item-only email: they cannot help it
    sender = "supplier-0001.example"
    emails = [
        _email("early", 2, _reading(_line(item_code=SHARED)), sender=sender),
        _teacher("t1", 5, sender),
        _teacher("t2", 6, sender),
    ]
    assert _build(emails).events == []


@pytest.mark.parametrize(
    ("sender", "cfg", "expected", "ignored", "not_learned"),
    [
        # audit 2 finding 2: two S1 emails from a shared domain map the whole domain to S1, and
        # another supplier's later email from it lands high on S1's PO
        (
            "mail.example",
            SenderConfig(),
            [("500", "supplier_item_unique", "high")],
            0,
            0,
        ),
        ("mail.example", SenderConfig(shared_domains=("mail.example",)), [], 3, 2),
        # no From address: still pooled as before (the empty-key change is the owner's call)
        ("", SenderConfig(), [("500", "supplier_item_unique", "high")], 0, 0),
    ],
    ids=["shared_domain_not_listed", "shared_domain_listed", "empty_key_unchanged"],
)
def test_shared_or_empty_sender_key_is_never_learned(
    sender: str,
    cfg: SenderConfig,
    expected: list[tuple[str, str, str]],
    ignored: int,
    not_learned: int,
) -> None:
    emails = [_teacher("t1", 1, sender), _teacher("t2", 2, sender)]
    emails.append(_email("late", 10, _reading(_line(item_code=SHARED)), sender=sender))
    result = _build(emails, cfg)
    got = [(e["n"], e["match_level"], e["match_confidence"]) for e in result.events]
    assert got == expected
    assert result.counts["mapped_senders"] == (1 if expected else 0)
    assert result.counts["sender_key_ignored"] == ignored
    assert result.counts["sender_evidence_not_learned"] == not_learned
    if not expected:
        assert result.lines[0]["match_level"] == "item_main_supplier_multi"


@pytest.mark.parametrize(
    ("teacher", "expected_item", "expected_fix"),
    [
        ("supplier-0001.example", ITEM_X, "supplier_code_map"),  # a supplier teaches its code
        ("spedizioni_0042.example", "ZZ-77", None),  # a forwarder's codes are not learned
    ],
)
def test_forwarder_not_learned(teacher: str, expected_item: str, expected_fix: str | None) -> None:
    cfg = SenderConfig(
        forwarder_overrides=("spedizioni_0042.example",),
        supplier_overrides={"supplier-0001.example": (S1,), "spedizioni_0042.example": (S1,)},
    )
    first = _email(
        "a",
        5,
        _reading(_line(order_number="500", item_code=ITEM_X, supplier_item_code="ZZ-77")),
        sender=teacher,
    )
    # later, the supplier writes only its own code
    second = _email(
        "b",
        10,
        _reading(_line(item_code="ZZ-77", supplier_item_code="ZZ-77")),
        sender="supplier-0001.example",
    )
    result = _build([first, second], cfg)
    line = result.lines[1]
    assert (line["item"], line["item_fix"]) == (expected_item, expected_fix)
    assert result.lines[0]["sender_role"] == (
        "forwarder" if teacher.startswith("spedizioni") else "supplier"
    )


def test_forwarder_detected_from_spread_gets_no_accounts() -> None:
    # quotes of orders of three suppliers before the email: a forwarder, never mapped
    sender = "spedizioni_0042.example"
    quotes = [
        _email(f"q{n}", 1 + k, sender=sender, body=f"ordine n. {n} del 03/03/2025")
        for k, n in enumerate(("500", "600", "800"))
    ]
    late = _email("late", 10, _reading(_line(item_code=SHARED)), sender=sender)
    result = _build([*quotes, late])
    assert result.counts["forwarders"] == 1
    assert result.lines[0]["sender_role"] == "forwarder"
    assert result.events == []  # the shared item is not ranked by any supplier


# ---- determinism and contract --------------------------------------------------------------------
def _mixed_emails() -> list[EmailInput]:
    sender = "supplier-0001.example"
    return [
        _teacher("t1", 1, sender),
        _teacher("t2", 2, sender),
        _email("q", 3, sender="innova.example", body=QUOTE_500, thread="T1"),
        _email(
            "r", 4, _reading(_line(item_code=SHARED)), sender="supplier-0009.example", thread="T1"
        ),
        _email("s", 5, _reading(_line(item_code=SHARED)), sender=sender),
        _email(
            "u",
            5,
            _reading(
                _line(order_number="500", item_code=None),
                _line(order_number="500", item_code=ITEM_X),
            ),
            sender=sender,
        ),
        _email("v", 6, _reading(_line(order_number="700", item_code=None)), sender=sender),
        _email("w", 7, _reading(_line(item_code=ITEM_Z), event_type="solicitation")),
    ]


def test_chronology_independent_of_input_order() -> None:
    emails = _mixed_emails()
    reference = _build(emails)
    assert reference.events  # the scenario produces events to compare
    rng = random.Random(7)
    orders = [list(reversed(emails))] + [rng.sample(emails, len(emails)) for _ in range(5)]
    for shuffled in orders:
        result = _build(shuffled)
        assert result.events == reference.events
        assert result.lines == reference.lines
        assert result.order_events == reference.order_events
        assert result.candidates == reference.candidates
        assert result.counts == reference.counts


# ---- stored line numbers (the event key survives export -> store) --------------------------------
def _three_lines(line_nos: tuple[int, ...] | None) -> EmailInput:
    reading = _reading(
        _line(order_number="500", item_code=ITEM_X),
        _line(order_number="500", item_code=ITEM_Y),
        _line(order_number="500", item_code=SHARED),
    )
    email = _email("e1", 10, reading)
    return EmailInput(**{**email.__dict__, "line_nos": line_nos})


def test_stored_line_numbers_give_the_export_keys() -> None:
    result = _build([_three_lines((1, 3, 4))], MAPPED)
    keys = [event_key_of(row) for row in result.events]
    assert keys == ["e1|1", "e1|3", "e1|4"]
    assert [r["line_no"] for r in result.lines] == [1, 3, 4]
    # silver's export carries the stored line_no: the same keys
    export = [{"email_id": "e1", "line_no": n, "event_scope": "line"} for n in (1, 3, 4)]
    assert keys == [event_key_of(row) for row in export]


def test_without_stored_numbers_lines_are_numbered_by_position() -> None:
    result = _build([_three_lines(None)], MAPPED)
    assert [event_key_of(row) for row in result.events] == ["e1|1", "e1|2", "e1|3"]


@pytest.mark.parametrize("line_nos", [(1, 3), (1, 3, 3)], ids=["too_few", "repeated"])
def test_stored_line_numbers_must_fit_the_reading(line_nos: tuple[int, ...]) -> None:
    with pytest.raises(ValueError, match="line_nos"):
        _build([_three_lines(line_nos)], MAPPED)


def test_duplicate_email_ids_are_refused() -> None:
    email = _email("e1", 10, _reading(_line(item_code=ITEM_X)))
    with pytest.raises(ValueError, match="more than once"):
        _build([email, email])


def test_rows_match_contract_schema() -> None:
    result = _build(_mixed_emails())
    events = result.events
    assert events
    assert all(tuple(row) == EVENT_COLUMNS for row in events)
    assert tuple(cs.DELAY_EVENTS.schema.names) == EVENT_COLUMNS
    table = pa.Table.from_pylist(events, schema=cs.DELAY_EVENTS.schema)  # types convert exactly
    assert table.num_rows == len(events)
    spec = cs.DELAY_EVENTS
    for column in (*spec.key, *spec.required):
        if column in ("s",):  # the series may be empty, never null
            continue
        assert all(row[column] is not None for row in events), column
    for column, allowed in spec.enums.items():
        values = {row[column] for row in events} - {None}
        assert values <= allowed, column
    keys = [tuple(row[c] for c in spec.key) for row in events]
    assert len(keys) == len(set(keys))
    assert {row["event_scope"] for row in events} == {"line", "order"}


def test_backtest_columns_come_from_the_po_line() -> None:
    lines = (*PO_LINES[:1], _po("900", "1", ITEM_W, received=date(2025, 6, 25)))
    index = PackageIndex(lines, CATALOGUE, LINKING)
    reading = _reading(_line(order_number="900", item_code=ITEM_W, quantity=20))
    email = _email("e1", 10, reading, body=DATE_TEXT + " 20 pz")
    [event] = build_delay_events([email], index, LINKING, MAPPED, own_domains=OWN).events
    assert event["d_received"] == date(2025, 6, 25)
    assert event["actual_minus_new_date"] == 5
    assert event["qty_above_po"] is True


def test_index_and_builder_config_must_match() -> None:
    """One LinkingConfig: candidates() reads the index's, the order fan-out the builder's."""
    index = PackageIndex([], {}, cfg=LinkingConfig(candidate_window_days=10))
    with pytest.raises(ValueError, match="same LinkingConfig"):
        build_delay_events([], index, LinkingConfig(), SenderConfig(), own_domains=frozenset())


def test_v3_quality_reason_maps_to_part_a() -> None:
    from steps.s03_po_line.delay_events import _REASON_TO_PART_A

    assert _REASON_TO_PART_A["quality"] in cs.REASONS
