"""Shared Message-IDs (26 Nov): supplier systems reuse one Message-ID for different messages. The
mail store keeps each message (a distinct id for a later one, the first copy's id unchanged),
true duplicates still dedupe, the extract step keys each message apart, and a reply to a shared
id resolves to the copy it answers. Temp stores and `example.test` mail only."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from steps.s01_email_in.mail_store import (
    MailStore,
    StoredEmail,
    email_id_for,
    normal_subject,
    parent_of,
    variant_email_id,
)
from steps.s01_email_in.mailbox import MailMessage
from steps.s02_delay_event.extract import _add_mail, _email_ids, _unique
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.store_inputs import StoreEventInputs
from steps.shared.workdays import ROME

MID = "<shared@supplier.example.test>"
SENT = datetime(2025, 6, 16, 9, 0, tzinfo=UTC)
AS_OF = date(2025, 6, 30)


def _msg(**extra: Any) -> MailMessage:
    base: dict[str, Any] = {
        "message_id": MID,
        "thread_id": "t-1",
        "sent_at": SENT,
        "sender_domain": "supplier.example.test",
        "sender_key": "supplier.example.test",
        "subject": "Conferma ordine",
        "body": "Consegna prevista 10/07/2025",
    }
    return MailMessage(**{**base, **extra})


@pytest.fixture
def store(tmp_path: Path) -> MailStore:
    return MailStore(tmp_path / "mail.duckdb")


# ---- the mail store -----------------------------------------------------------------------------
@dataclass(frozen=True)
class CopyCase:
    name: str
    second: dict[str, Any]  # what differs in the second message with the same Message-ID
    stored: bool  # True: another message, stored under a variant id; False: a duplicate


COPY_CASES = (
    CopyCase("true_duplicate", {}, False),
    CopyCase("same_time_and_sender_other_subject", {"subject": "altro"}, False),
    CopyCase("same_time_and_sender_other_body", {"body": "altro testo"}, False),
    CopyCase("other_send_time", {"sent_at": SENT + timedelta(days=3)}, True),
    CopyCase("other_sender", {"sender_key": "other.example.test"}, True),
    CopyCase("undated_vs_dated", {"sent_at": None}, True),
)


@pytest.mark.parametrize("case", COPY_CASES, ids=lambda c: c.name)
def test_a_shared_message_id_keeps_each_message(store: MailStore, case: CopyCase) -> None:
    first, second = _msg(), _msg(**case.second)
    assert store.add(first, "run-1") == email_id_for(MID)  # the first copy's id never moves
    got = store.add(second, "run-2")
    if case.stored:
        assert got == variant_email_id(second) != email_id_for(MID)
        assert got is not None and "@" not in got
        assert store.stored_id(second) == got
        # the same message again is a duplicate of its own row
        assert store.add(second, "run-3") is None
    else:
        assert got is None
        assert store.stored_id(second) == email_id_for(MID)
    assert store.counts()["messages"] == 1 + case.stored
    assert store.stored_id(first) == email_id_for(MID)
    store.close()


def test_ids_of_messages_without_a_shared_id_do_not_change(store: MailStore) -> None:
    # the id of a message whose Message-ID nobody else uses is the one stores already hold
    for n in range(3):
        msg = _msg(message_id=f"<m{n}@supplier.example.test>")
        assert store.add(msg, "run-1") == email_id_for(msg.message_id)
    assert set(store.email_ids().values()) == {
        email_id_for(f"<m{n}@supplier.example.test>") for n in range(3)
    }
    store.close()


def test_variant_ids_are_stable_and_tell_messages_apart() -> None:
    a = _msg(sent_at=SENT + timedelta(days=1))
    assert variant_email_id(a) == variant_email_id(replace(a))
    assert variant_email_id(a) != variant_email_id(replace(a, body="altro"))
    assert variant_email_id(a) != variant_email_id(replace(a, sender_key="x.example.test"))
    assert variant_email_id(a).startswith("m-") and "@" not in variant_email_id(a)


def test_ids_by_message_id_and_time_map_each_copy(store: MailStore) -> None:
    later = _msg(sent_at=SENT + timedelta(days=2))
    first_id, later_id = store.add(_msg(), "run-1"), store.add(later, "run-1")
    by_time = store.ids_by_message_id_and_time()
    mid = MID.strip("<>")
    assert by_time[(mid, datetime(2025, 6, 16, 9, 0))] == first_id
    assert by_time[(mid, datetime(2025, 6, 18, 9, 0))] == later_id
    assert store.email_ids() == {mid: first_id}  # the first copy, as before
    store.close()


def test_imported_shared_ids_keep_their_export_ids(store: MailStore) -> None:
    # readings-import stores each export row under its own id; the mailbox copies are known
    a, b = _msg(), _msg(sent_at=SENT + timedelta(days=1))
    assert store.add(a, "import", email_id="41", source="x", source_id="41") == "41"
    assert store.add(b, "import", email_id="42", source="x", source_id="42") == "42"
    assert store.add(a, "run-1") is None and store.add(b, "run-1") is None
    assert store.counts()["messages"] == 2
    ids = _email_ids(store, _unique([a, b]))
    assert sorted(ids.values()) == ["41", "42"]
    store.close()


# ---- subjects and parents -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("RE: Conferma  ordine", "CONFERMA ORDINE"),
        ("R: I: Fwd: conferma ordine", "CONFERMA ORDINE"),
        ("AW: RE[2]: Conferma ordine", "CONFERMA ORDINE"),
        ("Conferma ordine", "CONFERMA ORDINE"),
        ("Reso merce", "RESO MERCE"),  # a word that starts like a prefix is kept
        (None, ""),
    ],
)
def test_normal_subject(subject: str | None, expected: str) -> None:
    assert normal_subject(subject) == expected


def _stored(email_id: str, day: int, subject: str) -> StoredEmail:
    return StoredEmail(
        email_id, "shared@x", "t", "", "s", "s", datetime(2025, 6, day, 9, tzinfo=ROME), subject, ""
    )


COPIES = (
    _stored("a", 10, "Ordine 1"),
    _stored("b", 12, "Ordine 2"),
    _stored("c", 14, "Ordine 1"),
    _stored("d", 20, "Ordine 2"),
)


@pytest.mark.parametrize(
    ("day", "subject", "expected"),
    [
        (15, "RE: Ordine 2", "b"),  # the latest one before the reply with its subject
        (15, "RE: Ordine 1", "c"),
        (15, "RE: Altro", "c"),  # no subject match: the latest one before the reply
        (11, "RE: Ordine 2", "a"),  # its subject's copy is later: the latest before it
        (9, "RE: Ordine 1", ""),  # none before: the caller keeps the first copy
        (21, "RE: Ordine 2", "d"),
    ],
)
def test_parent_of_a_shared_message_id(day: int, subject: str, expected: str) -> None:
    assert parent_of(COPIES, datetime(2025, 6, day, 9, tzinfo=ROME), subject) == expected


# ---- the extract step ---------------------------------------------------------------------------
def test_unique_drops_copies_and_tags_other_messages() -> None:
    a = _msg()
    b = _msg(sent_at=SENT + timedelta(days=1))
    c = _msg(message_id="<other@supplier.example.test>")
    out = _unique([a, replace(a, subject="copia"), b, c, b])
    assert [m.key for m in out][0] == a.message_id and out[2].key == c.message_id
    assert out[1].variant and out[1].key != a.message_id
    assert len({m.key for m in out}) == 3


def test_email_ids_and_add_mail_agree(store: MailStore) -> None:
    a, b = _msg(), _msg(sent_at=SENT + timedelta(days=1), subject="RE: Conferma ordine")
    messages = _unique([a, b])
    ids = _email_ids(store, messages)
    assert ids == {a.key: email_id_for(MID), messages[1].key: variant_email_id(b)}
    given: dict[str, str] = {}
    counts: Counter[str] = Counter()
    _add_mail(store, messages, AS_OF, "run-1", counts, given)
    assert given == ids and counts["mail_added"] == 2
    # the next night: both known, mapped by Message-ID and send time
    assert _email_ids(store, messages) == ids
    _add_mail(store, messages, AS_OF, "run-2", counts, given)
    assert counts["mail_known"] == 2 and given == ids
    store.close()


# ---- the store-backed reader --------------------------------------------------------------------
def test_a_reply_resolves_to_the_shared_copy_it_answers(tmp_path: Path) -> None:
    mail = MailStore(tmp_path / "mail.duckdb")
    readings = ReadingsStore(tmp_path / "readings.duckdb")
    first = _msg(subject="Ordine 1")
    second = _msg(sent_at=SENT + timedelta(days=2), subject="Ordine 2")
    third = _msg(sent_at=SENT + timedelta(days=4), subject="Ordine 1")
    reply = _msg(
        message_id="<reply@innova.example>",
        sent_at=SENT + timedelta(days=3),
        sender_key="innova.example",
        sender_domain="innova.example",
        subject="RE: Ordine 2",
        in_reply_to=MID,
    )
    ids = [mail.add(m, "run-1") for m in (first, second, third, reply)]
    given = StoreEventInputs(mail, readings, ReadingKey("fake", "m", "v3")).emails(AS_OF)
    [answer] = [e for e in given if e.email_id == ids[3]]
    assert answer.in_reply_to == ids[1]  # not the first copy, not the later one
    mail.close()
    readings.close()
