"""Mail store (steps/s01_email_in/mail_store.py), on temp dirs and generated `example.test` mail."""

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest

from innova_agent.cli import main
from steps.s01_email_in.mail_store import MailStore, email_id_for, thread_key
from steps.s01_email_in.mailbox import MailMessage, parse_message
from steps.shared.stores.core import MigrationError
from tests.nightly_helpers import FakeMail, mail_bytes, make_pdf

SENDER = "Ufficio Vendite <vendite@supplier.example.test>"
FILLER = "Descrizione articolo valvola ottone filettata " * 4  # enough text to be readable


def _msg(mid: str = "<m1@supplier.example.test>", **extra: object) -> MailMessage:
    mail = FakeMail(
        message_id=mid,
        sender=SENDER,
        subject="Conferma ordine",
        body="Consegna prevista 10/07/2025",
        sent=datetime(2025, 6, 16, 9, 0, tzinfo=UTC),
        pdfs=(("conferma.pdf", make_pdf([f"Consegna: 10/07/2025\n{FILLER}"])),),
        forwarded_pdfs=(("vecchio.pdf", make_pdf([f"Consegna: 01/07/2025\n{FILLER}"])),),
    )
    return parse_message(mail_bytes(replace(mail, **extra)), read_pdfs=True)  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path) -> MailStore:
    return MailStore(tmp_path / "stores" / "mail.duckdb")


def _columns(path: Path) -> dict[str, list[str]]:
    with duckdb.connect(str(path), read_only=True) as con:
        rows = con.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_name IN ('messages', 'message_ids', 'message_text', 'attachment_text')"
        ).fetchall()
    out: dict[str, list[str]] = {}
    for table, column in rows:
        out.setdefault(table, []).append(column)
    return out


def test_a_message_is_stored_without_any_address(store: MailStore, tmp_path: Path) -> None:
    email_id = store.add(_msg(), "run-1")
    assert email_id == email_id_for("<m1@supplier.example.test>")
    store.close()
    path = tmp_path / "stores" / "mail.duckdb"
    columns = _columns(path)
    flat = {c for cols in columns.values() for c in cols}
    assert not flat & {"from_", "from", "to", "cc", "address", "sender", "filename"}
    with duckdb.connect(str(path), read_only=True) as con:
        row = con.execute(
            "SELECT email_id, thread_id, sender_key, sender_domain, sent_at, sent_date, "
            "first_seen_run FROM messages"
        ).fetchone()
        pdfs = con.execute("SELECT n, origin, status FROM attachment_text ORDER BY n").fetchall()
    assert row is not None
    assert "@" not in row[0] and "@" not in row[1]
    assert row[2:4] == ("supplier.example.test", "supplier.example.test")
    assert row[4] == datetime(2025, 6, 16, 9, 0)  # UTC
    assert row[5:] == (date(2025, 6, 16), "run-1")
    assert pdfs == [(1, "own", "ok"), (2, "forwarded", "ok")]


def test_insert_only_the_first_copy_wins(store: MailStore) -> None:
    assert store.add(_msg(), "run-1") is not None
    assert store.add(_msg(subject="altro testo"), "run-2") is None
    counts = store.counts()
    assert counts["messages"] == 1 and counts["message_text"] == 1
    [stored] = store.dated_until(date(2025, 6, 16))
    assert stored.subject == "Conferma ordine"
    store.close()


def test_imported_mail_keeps_the_export_id(store: MailStore) -> None:
    msg = _msg()
    assert store.add(msg, "import", email_id="42", source="emails.parquet", source_id="42") == "42"
    # a second export row with the same Message-ID keeps its own id (the map is fixed)
    assert store.add(msg, "import", email_id="43", source="emails.parquet", source_id="43") == "43"
    assert store.add(msg, "import", email_id="42", source="emails.parquet", source_id="42") is None
    # the mailbox copy of an imported message is not stored again
    assert store.add(msg, "run-1") is None
    assert store.counts()["message_ids"] == 2
    assert store.first_by_message_id(date(2025, 6, 16)) == {"m1@supplier.example.test": "42"}
    with pytest.raises(ValueError, match="@"):
        store.add(msg, "import", email_id="x@y", source="emails.parquet", source_id="44")
    with pytest.raises(ValueError, match="source"):
        store.add(msg, "import", email_id="45")
    store.close()


def test_preflight_reads_give_ids_send_times_and_the_source_map(store: MailStore) -> None:
    night = store.add(_msg(), "run-1")
    assert night is not None
    store.add(
        _msg("<M2@supplier.example.test>"), "import", email_id="42", source="x", source_id="7"
    )
    undated = _msg(" m3@supplier.example.test ", sent=None)
    store.add(undated, "import", email_id="43", source="y", source_id="8")
    assert store.message_ids_by_email_id() == {
        night: "m1@supplier.example.test",
        "42": "M2@supplier.example.test",  # normalised: no brackets, the case kept
        "43": "m3@supplier.example.test",
    }
    assert store.sent_at_by_email_id() == {
        night: datetime(2025, 6, 16, 9, 0),  # UTC, naive
        "42": datetime(2025, 6, 16, 9, 0),
        "43": None,
    }
    assert store.source_ids("x") == {"7": "42"}
    assert store.source_ids("unknown") == {}
    store.close()


def test_undated_mail_is_kept_but_not_dated(store: MailStore) -> None:
    store.add(_msg(sent=None), "run-1")
    assert store.undated() == 1
    assert store.dated_until(date(2030, 1, 1)) == []
    store.close()


def test_ids_never_hold_an_at_sign() -> None:
    assert "@" not in email_id_for("<a.b@c.example.test>")
    assert email_id_for("<a.b@c.example.test>") == email_id_for(" a.b@c.example.test ")
    assert "@" not in thread_key("<a.b@c.example.test>")
    assert thread_key("1790123456789") == "1790123456789"


def test_read_only_store_is_never_created(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        MailStore.read_only(tmp_path / "missing.duckdb")
    with duckdb.connect(str(tmp_path / "empty.duckdb")):
        pass
    with pytest.raises(MigrationError):
        MailStore.read_only(tmp_path / "empty.duckdb")


def test_stores_info_prints_mail_counts(
    store: MailStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store.add(_msg(), "run-1")
    store.close()
    assert (
        main(["stores", "info", "--store", "mail", str(tmp_path / "stores" / "mail.duckdb")]) == 0
    )
    out = capsys.readouterr().out
    assert "mail: schema version 1" in out and "attachment_text: 2" in out
