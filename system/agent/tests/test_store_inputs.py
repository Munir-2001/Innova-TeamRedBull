"""The store-backed events reader (steps/s03_po_line/store_inputs.py): a night built from the
mail and readings stores gives the same `delay_events` as `InMemoryEventInputs` on the same
emails. Temp stores, the synthetic package and `example.test` senders only."""

import json
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
import yaml

from innova_agent import cli
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.s01_email_in.attachments import own_pdf_text
from steps.s01_email_in.mail_store import MailStore, email_id_for, thread_key
from steps.s01_email_in.mailbox import MailMessage, parse_message
from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.llm_v3 import V3Reading
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.delay_events import EmailInput
from steps.s03_po_line.package_events import (
    EventInputs,
    EventsError,
    InMemoryEventInputs,
    write_delay_events,
)
from steps.s03_po_line.store_inputs import StoreEventInputs
from steps.shared.contract import schema as cs
from steps.shared.engine.keys import event_key_of
from steps.shared.nightly.config import ExtractConfig, load_config
from steps.shared.workdays import ROME
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    export_section,
    mail_bytes,
    make_pdf,
    open_po_line,
    write_mbox,
)

AS_OF = date(2025, 6, 16)
KEY = ReadingKey("fake", "fake-model", "v3-test")
SENDER = "Ufficio Vendite <vendite@supplier.example.test>"
FILLER = "Descrizione articolo valvola ottone filettata " * 4  # enough text to be readable


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def po(original: Path) -> OpenLine:
    return open_po_line(original, AS_OF)


@pytest.fixture
def extract(tmp_path: Path) -> ExtractConfig:
    raw: dict[str, Any] = {
        "output_root": "out",
        "export": export_section(tmp_path / "unused.duckdb"),
        "extract": {
            "mailbox": {"kind": "mbox", "path": write_mbox(tmp_path / "in.mbox", []).name},
            "own_domains": [OWN_DOMAIN],
            "readings": "v2",
        },
        "stores": {"root": "stores"},
        "delay_events": {"source": "store", "reading_key": asdict(KEY)},
    }
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    cfg = load_config(path).extract
    assert cfg is not None
    return cfg


def _line(po: OpenLine, **extra: Any) -> dict[str, Any]:
    return {
        "order_number": po.n,
        "item_code": po.item,
        "quantity": po.qty,
        "new_date": "2025-07-10",
        "date_kind": "arrival",
        **extra,
    }


def _reading(lines: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "event_type": "new_delivery_date",
        "sender_role": "supplier",
        "affects_delivery": True,
        "reason_category": "production_capacity",
        "reason_summary": "synthetic",
        "order_numbers": sorted({str(line["order_number"]) for line in lines}),
        "supplier_refs": [],
        "lines": lines,
        "proposed_date": None,
        "confidence": "high",
    }


@dataclass(frozen=True)
class Mail:
    fake: FakeMail
    reading: dict[str, Any] | None = None
    line_nos: tuple[int, ...] | None = None


def _mail(n: int, sent: datetime | None, body: str, **extra: Any) -> FakeMail:
    return FakeMail(
        message_id=f"<m{n}@supplier.example.test>",
        sender=SENDER,
        subject=f"Ordine {n}",
        body=body,
        sent=sent,  # type: ignore[arg-type]  # None: a message without a Date header
        **extra,
    )


def _store_reading(readings: ReadingsStore, email_id: str, msg: MailMessage, mail: Mail) -> None:
    assert mail.reading is not None
    reading = V3Reading.model_validate(mail.reading)
    sent = msg.sent_at.astimezone(ROME).date() if msg.sent_at else AS_OF
    numbers = mail.line_nos or tuple(range(1, len(reading.lines) + 1))
    key = {"run_id": "r1", "message_id": email_id, **asdict(KEY), "attempt": 1}
    run = {
        **key,
        "status": "ok",
        "sent_date": sent,
        **{k: mail.reading[k] for k in ("event_type", "sender_role", "reason_category")},
        "affects_delivery": mail.reading["affects_delivery"],
        "reason_summary": mail.reading["reason_summary"],
        "order_numbers": json.dumps(mail.reading["order_numbers"]),
        "supplier_refs": json.dumps(mail.reading["supplier_refs"]),
        "proposed_date": None,
        "confidence": mail.reading["confidence"],
        "n_lines": len(reading.lines),
    }
    lines = [
        {**key, **asdict(clean_line(no, line, sent, msg.body, own_pdf_text(msg.attachments))[0])}
        for no, line in zip(numbers, reading.lines, strict=True)
    ]
    readings.insert_reading(run, lines)


def _night(tmp_path: Path, mails: list[Mail]) -> tuple[MailStore, ReadingsStore, list[EmailInput]]:
    """The stores holding `mails`, and the same emails built by hand for InMemoryEventInputs."""
    mail_store = MailStore(tmp_path / "stores" / "mail.duckdb")
    readings = ReadingsStore(tmp_path / "stores" / "readings.duckdb")
    expected: list[EmailInput] = []
    known: set[str] = set()
    for mail in mails:
        msg = parse_message(mail_bytes(mail.fake), read_pdfs=True)
        email_id = mail_store.add(msg, "run-1")
        assert email_id is not None
        if mail.reading is not None:
            _store_reading(readings, email_id, msg, mail)
        if msg.sent_at is None:
            continue
        parent = email_id_for(msg.in_reply_to) if msg.in_reply_to else ""
        expected.append(
            EmailInput(
                email_id=email_id,
                sent_at=msg.sent_at.astimezone(ROME),
                thread_id=thread_key(msg.thread_id),
                in_reply_to=parent if parent in known else "",
                sender_key=msg.sender_key,
                sender_domain=msg.sender_domain,
                subject=msg.subject,
                body=msg.body,
                reading=V3Reading.model_validate(mail.reading) if mail.reading else None,
                line_nos=(mail.line_nos or (1,)) if mail.reading else None,
                pdf_text=own_pdf_text(msg.attachments),
            )
        )
        known.add(email_id)
    return mail_store, readings, expected


def _events(original: Path, folder: Path, reader: Any, cfg: ExtractConfig) -> list[dict[str, Any]]:
    package = folder / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    write_delay_events(package, reader, cfg, AS_OF)
    return pq.read_table(package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).to_pylist()


def test_store_night_equals_the_in_memory_night(
    original: Path, po: OpenLine, extract: ExtractConfig, tmp_path: Path
) -> None:
    body = f"Ordine {po.n}: nuova data di consegna 10/07/2025"
    other = _line(po, order_number="999999", item_code=None)
    mails = [
        Mail(_mail(1, at(AS_OF - timedelta(days=2)), body), _reading([_line(po)])),
        Mail(
            _mail(
                2, at(AS_OF - timedelta(days=1)), "Grazie", in_reply_to="<m1@supplier.example.test>"
            )
        ),
        Mail(
            _mail(3, at(AS_OF, 10), body),
            _reading([other, _line(po), other]),
            line_nos=(1, 3, 4),
        ),
        Mail(_mail(4, at(AS_OF + timedelta(days=1)), body), _reading([_line(po)])),  # after as_of
        Mail(_mail(5, None, body), _reading([_line(po)])),  # no date
    ]
    mail_store, readings, expected = _night(tmp_path, mails)
    store = StoreEventInputs(mail_store, readings, KEY)

    given = store.emails(AS_OF)

    assert given == [e for e in expected if e.sent_at.date() <= AS_OF]
    assert [e.line_nos for e in given] == [(1,), None, (1, 3, 4)]
    assert given[1].in_reply_to == given[0].email_id  # the reply resolved to its parent
    assert store.counts["emails_without_date"] == 1 and store.counts["replies_resolved"] == 1
    assert all("@" not in i for e in given for i in (e.email_id, e.thread_id, e.in_reply_to))

    ours = _events(original, tmp_path / "store", store, extract)
    theirs = _events(original, tmp_path / "memory", InMemoryEventInputs(expected), extract)
    assert ours == theirs
    assert len(ours) == 2
    assert {event_key_of(r) for r in ours} == {event_key_of(r) for r in theirs}
    assert sorted(r["line_no"] for r in ours) == [1, 3]  # the stored number, not position 2
    assert all("@" not in str(r["email_id"]) for r in ours)
    mail_store.close()
    readings.close()


@pytest.mark.parametrize(("forwarded", "events"), [(False, 1), (True, 0)])
def test_a_date_only_in_a_pdf_counts_only_when_the_pdf_is_the_emails_own(
    original: Path,
    po: OpenLine,
    extract: ExtractConfig,
    tmp_path: Path,
    forwarded: bool,
    events: int,
) -> None:
    pdf = (("conferma.pdf", make_pdf([f"Consegna: 10/07/2025\n{FILLER}"])),)
    fake = _mail(1, at(AS_OF), f"Ordine {po.n}: vedi conferma allegata")
    fake = replace(fake, forwarded_pdfs=pdf) if forwarded else replace(fake, pdfs=pdf)
    mail_store, readings, _ = _night(tmp_path, [Mail(fake, _reading([_line(po)]))])

    rows = _events(original, tmp_path, StoreEventInputs(mail_store, readings, KEY), extract)

    assert len(rows) == events
    if events:
        assert (rows[0]["date_status"], rows[0]["new_date"]) == ("explicit", date(2025, 7, 10))
    mail_store.close()
    readings.close()


def test_an_email_late_in_the_utc_day_counts_for_the_next_rome_day(tmp_path: Path) -> None:
    late = datetime(2025, 6, 15, 23, 30, tzinfo=UTC)  # 01:30 on 16 June in Rome
    mail_store, readings, _ = _night(tmp_path, [Mail(_mail(1, late, "testo"))])
    store = StoreEventInputs(mail_store, readings, KEY)

    assert store.emails(date(2025, 6, 15)) == []
    [email] = store.emails(date(2025, 6, 16))
    assert email.sent_at.date() == date(2025, 6, 16)
    assert email.sent_at == late
    mail_store.close()
    readings.close()


def test_stored_line_numbers_are_kept(po: OpenLine, tmp_path: Path) -> None:
    lines = [_line(po), _line(po, quantity=1.0), _line(po, quantity=2.0)]
    mail = Mail(_mail(1, at(AS_OF), "testo"), _reading(lines), line_nos=(1, 3, 4))
    mail_store, readings, _ = _night(tmp_path, [mail])

    [email] = StoreEventInputs(mail_store, readings, KEY).emails(AS_OF)

    assert email.line_nos == (1, 3, 4)
    assert email.reading is not None
    assert [line.quantity for line in email.reading.lines] == [po.qty, 1.0, 2.0]
    mail_store.close()
    readings.close()


def test_later_days_read_the_stored_lines_once_and_give_the_same_emails(
    po: OpenLine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store simulation asks the same reader every day: the lines of a read email are read
    once, and every day gives what a new reader gives."""
    lines = [_line(po), _line(po, quantity=1.0)]
    mails = [
        Mail(_mail(1, at(AS_OF), "uno"), _reading(lines), line_nos=(1, 3)),
        Mail(_mail(2, at(AS_OF + timedelta(days=1)), "due"), _reading([_line(po)])),
        Mail(_mail(3, at(AS_OF + timedelta(days=2)), "tre"), None),
    ]
    mail_store, readings, _ = _night(tmp_path, mails)
    asked: list[str] = []
    real = ReadingsStore.lines

    def counted(self: ReadingsStore, key: ReadingKey, message_id: str) -> list[dict[str, Any]]:
        asked.append(message_id)
        return real(self, key, message_id)

    monkeypatch.setattr(ReadingsStore, "lines", counted)
    days = [AS_OF + timedelta(days=offset) for offset in range(4)]
    reused = StoreEventInputs(mail_store, readings, KEY)
    seen = []
    for day in days:
        seen.append((reused.emails(day), dict(reused.counts)))
    assert len(asked) == len(set(asked)) == 2  # one read per read email, over the four days
    monkeypatch.undo()
    for day, (got, counts) in zip(days, seen, strict=True):
        fresh = StoreEventInputs(mail_store, readings, KEY)
        assert got == fresh.emails(day) and counts == dict(fresh.counts)
    assert [len(got) for got, _ in seen] == [1, 2, 3, 3]
    mail_store.close()
    readings.close()


def test_a_reading_of_another_key_is_not_used(po: OpenLine, tmp_path: Path) -> None:
    mail_store, readings, _ = _night(
        tmp_path, [Mail(_mail(1, at(AS_OF), "t"), _reading([_line(po)]))]
    )
    other = StoreEventInputs(mail_store, readings, ReadingKey("fake", "fake-model", "v4"))

    [email] = other.emails(AS_OF)

    assert email.reading is None and email.line_nos is None
    mail_store.close()
    readings.close()


def _other_key_reading(readings: ReadingsStore) -> None:
    """One successful reading under a second key, of a message the mail store does not hold."""
    key = asdict(replace(KEY, model="second-model"))
    run = {"run_id": "r2", "message_id": "elsewhere", **key, "attempt": 1, "status": "ok"}
    readings.insert_reading({**run, "sent_date": AS_OF, "n_lines": 0}, [])


@pytest.mark.parametrize(
    ("key", "for_key"),
    [
        (KEY, 2),
        (replace(KEY, provider="altro"), 0),
        (replace(KEY, model="altro-modello"), 0),
        (replace(KEY, prompt_version="v9"), 0),
    ],
    ids=["the key", "wrong provider", "wrong model", "wrong prompt"],
)
def test_counts_name_the_key(po: OpenLine, tmp_path: Path, key: ReadingKey, for_key: int) -> None:
    later = AS_OF + timedelta(days=3)  # read already, sent after as_of: counted all the same
    mails = [
        Mail(_mail(1, at(AS_OF), "t"), _reading([_line(po)])),
        Mail(_mail(2, at(later), "t"), _reading([_line(po)])),
    ]
    mail_store, readings, _ = _night(tmp_path, mails)
    _other_key_reading(readings)
    store = StoreEventInputs(mail_store, readings, key)

    for as_of, emails in ((AS_OF, 1), (AS_OF - timedelta(days=5), 0)):
        assert len(store.emails(as_of)) == emails
        assert store.counts["readings_for_key"] == for_key  # store-wide, not cut at as_of
        assert store.counts["reading_keys_in_store"] == 2
    mail_store.close()
    readings.close()


WRONG = ReadingKey("altro", "altro-modello", "v9")
KEY_CASES: list[tuple[str, int, ReadingKey | None, bool]] = [
    # (case, emails stored, the reader's key (None: InMemoryEventInputs), refused)
    ("mail, key absent, another key present", 1, WRONG, True),
    ("mail, key present", 1, KEY, False),
    ("empty mail store", 0, WRONG, False),
    ("in-memory reader", 1, None, False),
]


@pytest.mark.parametrize(
    ("stored", "key", "refused"), [c[1:] for c in KEY_CASES], ids=[c[0] for c in KEY_CASES]
)
def test_a_key_with_no_readings_fails_the_step(
    original: Path,
    po: OpenLine,
    extract: ExtractConfig,
    tmp_path: Path,
    stored: int,
    key: ReadingKey | None,
    refused: bool,
) -> None:
    body = f"Ordine {po.n}: nuova data di consegna 10/07/2025"
    mails = [Mail(_mail(1, at(AS_OF), body), _reading([_line(po)]))][:stored]
    mail_store, readings, expected = _night(tmp_path, mails)
    reader: EventInputs = (
        InMemoryEventInputs(expected)
        if key is None
        else StoreEventInputs(mail_store, readings, key)
    )
    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    files = [package / cs.CONTRACT_DIR / name for name in (cs.DELAY_EVENTS.file, "MANIFEST.json")]
    before = [f.read_bytes() for f in files]

    if refused:
        with pytest.raises(EventsError, match="delay_events.reading_key") as caught:
            write_delay_events(package, reader, extract, AS_OF)
        message = str(caught.value)
        assert "the store holds 1 other key(s)" in message
        for value in (*KEY.params(), *WRONG.params()):
            assert value not in message
        assert [f.read_bytes() for f in files] == before  # raised before the table is replaced
    else:
        counts = write_delay_events(package, reader, extract, AS_OF)
        assert counts["delay_events"] == stored and counts["emails"] == stored
        if key is None:
            assert "readings_for_key" not in counts
        else:
            assert counts["readings_for_key"] == stored
    mail_store.close()
    readings.close()


def test_simulate_cli_reads_the_stores(
    original: Path, po: OpenLine, extract: ExtractConfig, tmp_path: Path
) -> None:
    body = f"Ordine {po.n}: nuova data di consegna 10/07/2025"
    mail_store, readings, _ = _night(
        tmp_path, [Mail(_mail(1, at(AS_OF), body), _reading([_line(po)]))]
    )
    mail_store.close()
    readings.close()
    stores = tmp_path / "stores"
    args = [
        "simulate", "--package", str(original), "--root", str(tmp_path / "sims"),
        "--from", AS_OF.isoformat(), "--to", AS_OF.isoformat(), "--source", "store",
        "--config", str(tmp_path / "nightly.yaml"),
        "--mail-store", str(stores / "mail.duckdb"),
        "--readings-store", str(stores / "readings.duckdb"),
    ]  # fmt: skip
    assert cli.main(args) == 1  # no reading key

    assert cli.main([*args, "--reading-key", "fake/fake-model/v3-test"]) == 0

    [day] = (tmp_path / "sims").glob(f"*/days/{AS_OF.isoformat()}.json")
    assert json.loads(day.read_text("utf-8"))["events_step"]["delay_events"] == 1
