"""The mail listener (docs/reference/mail-listener.md): sources, idempotency, ordering, retries and
dead letters, and end to end on the synthetic package with fake / scripted providers: a delay
.eml dropped into the inbox folder becomes a new Today item, a confirmation .eml with a
generated PDF a Confirmations row, without restarting the API. Everything is synthetic
(`example.test` senders, the synthetic package's invented codes); no network."""

import json
import os
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from innova_agent import cli
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.config import Settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.listener import overlay
from innova_agent.listener.config import ListenerConfig
from innova_agent.listener.service import Listener, own_pdf_bytes
from innova_agent.llm.scripted import ScriptedExtractor
from steps.s01_email_in.listener_store import (
    ListenerStore,
    published_version,
    read_published,
)
from steps.s01_email_in.mail_store import email_id_for
from steps.s01_email_in.package import replace_table
from steps.s01_email_in.sources import (
    FolderSource,
    GmailConfig,
    GmailSource,
    ImapConfig,
    ImapSource,
    MboxReplaySource,
    RawMail,
    SourceError,
)
from steps.shared.contract import schema as cs
from steps.shared.llm.provider import FakePdfExtractor
from tests.conftest import TEST_TOKEN, _clear_caches
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    line,
    mail_bytes,
    make_pdf,
    open_po_line,
    reading,
    write_mbox,
)

AS_OF = date(2025, 6, 16)
DAY = date(2025, 6, 18)  # a Wednesday with no email of the package
SUPPLIER = "ufficio@supplier.example.test"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("listener-package")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def po(package: Path) -> OpenLine:
    return open_po_line(package, DAY)


def _cfg(root: Path, **kw: Any) -> ListenerConfig:
    return ListenerConfig(root=root, own_domains=(OWN_DOMAIN,), backoff_s=1.0, settle_s=0.0, **kw)


def _delay_mail(po: OpenLine, n: int = 1, sent: date = DAY, **kw: Any) -> FakeMail:
    return FakeMail(
        message_id=f"<delay-{n}@supplier.example.test>",
        sender=SUPPLIER,
        subject=f"Ritardo consegna ordine {po.n}",
        body=f"Ordine {po.n}: la consegna slitta, nuova data di consegna 10/07/2025",
        sent=at(sent),
        **kw,
    )


def _delay_reading(po: OpenLine) -> dict[str, Any]:
    return reading(
        lines=[line(order_number=po.n, item_code=po.item, quantity=po.qty, new_date="2025-07-10")]
    )


def _listener(package: Path, root: Path, *, steps: list[Any] | None = None, **kw: Any) -> Listener:
    sleeps: list[float] = kw.pop("sleeps", [])
    return Listener(
        _cfg(root, **kw.pop("cfg", {})),
        package,
        synthetic=True,
        extractor=ScriptedExtractor(steps or []),
        provider_kind="fake",
        sleep=sleeps.append,
        **kw,
    )


def _drop(folder: Path, name: str, mail: FakeMail) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(mail_bytes(mail))
    return path


# ---- sources ------------------------------------------------------------------------------------
def test_folder_source_offers_each_file_once_and_waits_for_a_file_being_written(
    tmp_path: Path, po: OpenLine
) -> None:
    now = [1000.0]
    source = FolderSource(tmp_path, settle_s=5.0, clock=lambda: now[0])
    path = _drop(tmp_path, "a.eml", _delay_mail(po))
    os.utime(path, (998.0, 998.0))  # modified 2 s ago: maybe still being written
    (tmp_path / "notes.txt").write_text("not mail")
    assert source.poll() == []
    now[0] = 1010.0
    assert [m.ref for m in source.poll()] == ["a.eml"]
    assert source.poll() == []  # offered once
    path.write_bytes(path.read_bytes() + b"\n")  # changed: offered again (the store dedups)
    os.utime(path, (999.0, 999.0))
    assert [m.ref for m in source.poll()] == ["a.eml"]
    with pytest.raises(SourceError):
        FolderSource(tmp_path / "missing").poll()


def test_folder_source_sorts_a_batch_by_send_time(tmp_path: Path, po: OpenLine) -> None:
    _drop(tmp_path, "a.eml", _delay_mail(po, 1, DAY + timedelta(days=1)))
    _drop(tmp_path, "b.eml", _delay_mail(po, 2, DAY))
    batch = FolderSource(tmp_path, settle_s=0.0).poll()
    assert [m.ref for m in batch] == ["b.eml", "a.eml"]
    assert FolderSource(tmp_path, settle_s=0.0).poll() != []  # a new source offers them again


def test_mbox_replay_yields_the_range_in_send_order_and_never_writes(tmp_path: Path) -> None:
    mails = [
        FakeMail(f"<m{k}@example.test>", SUPPLIER, f"s{k}", "b", at(DAY + timedelta(days=d)))
        for k, d in ((1, 3), (2, -5), (3, 1), (4, 0))
    ]
    box = write_mbox(tmp_path / "in.mbox", mails)
    before = box.read_bytes()
    source = MboxReplaySource(box, since=DAY, until=DAY + timedelta(days=3), batch=1)
    refs = [m.ref for m in source]
    assert refs == ["mbox:3", "mbox:2"]  # day 0, then day 1; day -5 and day 3 are out
    assert source.exhausted
    assert box.read_bytes() == before


def test_live_sources_are_config_only(monkeypatch: pytest.MonkeyPatch) -> None:
    for source in (
        GmailSource(GmailConfig(mailbox="acquisti@innova.example")),
        ImapSource(ImapConfig(host="imap.example.test", user="acquisti")),
    ):
        with pytest.raises(NotImplementedError, match="not connected"):
            source.poll()
    assert GmailConfig(mailbox="x").scopes == ("https://www.googleapis.com/auth/gmail.readonly",)


# ---- idempotency, ordering, retries -------------------------------------------------------------
def test_the_same_email_twice_is_one_item(package: Path, po: OpenLine, tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    _drop(inbox, "first.eml", _delay_mail(po))
    _drop(inbox, "copy.eml", _delay_mail(po))  # the same message saved twice
    with _listener(package, tmp_path / "root", steps=[_delay_reading(po)]) as listener:
        counts = listener.run(FolderSource(inbox, settle_s=0.0), once=True)
        again = listener.process(RawMail(mail_bytes(_delay_mail(po)), "x"), "folder")
        stored = listener.store.counts()
    assert counts["outcome_done"] == 1 and counts["outcome_already_done"] == 1
    assert again.status == "already_done"
    assert stored["arrivals"] == 1 and stored["events"] == 1


def test_a_reused_message_id_with_another_send_time_is_another_message(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    first = _delay_mail(po)
    other = replace(first, sent=at(DAY, 15), body=first.body + " (aggiornamento)")
    with _listener(package, tmp_path / "root", cfg={}) as listener:
        a = listener.process(RawMail(mail_bytes(first), "1"), "folder")
        b = listener.process(RawMail(mail_bytes(other), "2"), "folder")
    assert a.arrival_key != b.arrival_key
    assert a.status == "done" and b.status == "done"


def test_a_batch_is_processed_in_send_order_within_a_thread(tmp_path: Path, po: OpenLine) -> None:
    parent = _delay_mail(po)
    reply = FakeMail(
        "<reply-1@supplier.example.test>",
        SUPPLIER,
        f"Re: ordine {po.n}",
        "Vi confermiamo quanto sopra.",
        at(DAY, 12),
        in_reply_to=parent.message_id,
    )
    inbox = tmp_path / "inbox"
    _drop(inbox, "0-reply.eml", reply)  # the reply's file name sorts first
    _drop(inbox, "1-parent.eml", parent)
    cfg = _cfg(tmp_path / "root")
    with Listener(cfg, None, synthetic=True, triage_only=True) as listener:
        listener.run(FolderSource(inbox, settle_s=0.0), once=True)
        rules = listener.store.rule_counts()
    # the parent went first, so the reply saw a highlighted thread
    assert rules == {"delay:delay_words": 1, "unsure:thread_follow_up": 1}


def test_a_failing_email_is_retried_with_backoff_then_dead_lettered(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    sleeps: list[float] = []
    root = tmp_path / "root"
    raw = RawMail(mail_bytes(_delay_mail(po)), "bad.eml")
    down = [RuntimeError("provider down")] * 3
    with _listener(package, root, steps=down, sleeps=sleeps, cfg={"max_attempts": 3}) as lst:
        outcome = lst.process(raw, "folder")
        skipped = lst.process(raw, "folder")
        dead = lst.store.dead_letters()
    assert outcome.status == "dead_letter" and outcome.attempts == 3
    assert sleeps == [1.0, 2.0]  # doubling, none after the last try
    assert skipped.status == "skipped_dead"
    assert len(dead) == 1 and dead[0]["last_error"] == "provider_error:RuntimeError"
    assert (root / "dead" / f"{outcome.arrival_key}.eml").read_bytes() == raw.raw
    # retried by hand once the provider is back: done, one item
    with _listener(package, root, steps=[_delay_reading(po)]) as lst:
        retried = lst.process(raw, "folder", retry_dead=True)
        stored = lst.store.counts()
    assert retried.status == "done" and retried.n_events == 1
    assert stored["attempts"] == 4 and stored["arrivals"] == 1


def test_a_transient_failure_then_success_is_one_item(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    steps: list[Any] = [TimeoutError(), _delay_reading(po)]
    with _listener(package, tmp_path / "root", steps=steps) as listener:
        outcome = listener.process(RawMail(mail_bytes(_delay_mail(po)), "x"), "folder")
    assert (outcome.status, outcome.attempts, outcome.n_events) == ("done", 2, 1)


def test_other_mail_is_stored_but_not_read_or_highlighted(package: Path, tmp_path: Path) -> None:
    news = FakeMail(
        "<n1@news.example.test>", "info@news.example.test", "Novità", "catalogo", at(DAY)
    )
    extractor = ScriptedExtractor([])
    cfg = _cfg(tmp_path / "root")
    with Listener(cfg, package, synthetic=True, extractor=extractor) as listener:
        outcome = listener.process(RawMail(mail_bytes(news), "n"), "folder")
        assert listener.mail.counts()["messages"] == 1
    assert (outcome.kind, outcome.rule) == ("other", "no_signal")
    assert extractor.seen == []  # no LLM call
    _, arrivals = read_published(tmp_path / "root")
    assert arrivals == []  # not highlighted


def test_an_unsure_email_takes_the_kind_of_its_reading(
    package: Path, po: OpenLine, tmp_path: Path
) -> None:
    mail = FakeMail(
        "<u1@supplier.example.test>",
        SUPPLIER,
        f"Ordine {po.n}",
        "spediamo il 10/07/2025",
        at(DAY),
    )
    cfg = _cfg(tmp_path / "root", supplier_domains=("supplier.example.test",))
    extractor = ScriptedExtractor([_delay_reading(po)])
    with Listener(cfg, package, synthetic=True, extractor=extractor) as listener:
        outcome = listener.process(RawMail(mail_bytes(mail), "u"), "folder")
    assert (outcome.rule, outcome.kind, outcome.n_events) == ("supplier_date_or_order", "delay", 1)


def test_own_pdf_bytes_skip_forwarded_pdfs() -> None:
    mail = FakeMail(
        "<p@example.test>",
        SUPPLIER,
        "s",
        "b",
        at(DAY),
        pdfs=(("own.pdf", b"%PDF-own"),),
        forwarded_pdfs=(("fwd.pdf", b"%PDF-fwd"),),
    )
    assert own_pdf_bytes(mail_bytes(mail)) == {"own.pdf": b"%PDF-own"}


# ---- end to end: the API shows the new items without a restart ----------------------------------
@pytest.fixture
def api(package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    root = tmp_path / "root"
    monkeypatch.setenv("DATA_DIR", str(package))
    monkeypatch.setenv("LISTENER_ROOT", str(root))
    monkeypatch.setenv("CONFIRMATIONS_STORE", str(root / "confirmations.duckdb"))
    _clear_caches()
    events_api.clear_caches()
    overlay.reset()
    yield TestClient(create_app())
    events_api.clear_caches()
    overlay.reset()


def _get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, headers=HEADERS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_dropped_delay_email_becomes_a_new_today_item(
    api: TestClient, package: Path, po: OpenLine, tmp_path: Path
) -> None:
    root, inbox = tmp_path / "root", tmp_path / "inbox"
    before = _get(api, "/ui/events", as_of=DAY.isoformat())["items"]
    assert _get(api, "/ui/arrivals", as_of=DAY.isoformat())["available"] is True

    _drop(inbox, "delay.eml", _delay_mail(po))
    with _listener(package, root, steps=[_delay_reading(po)]) as listener:
        counts = listener.run(FolderSource(inbox, settle_s=0.0), once=True)
    assert counts["outcome_done"] == 1 and published_version(root)

    after = _get(api, "/ui/events", as_of=DAY.isoformat())["items"]  # same app, no restart
    new = [c for c in after if c["key"] not in {b["key"] for b in before}]
    assert len(new) == 1
    card = new[0]
    assert card["key"] == f"announced-{overlay.LISTENER_EVENT_ID_BASE + 1}"
    assert (card["po_line"]["n"], card["item"]) == (po.n, po.item)
    assert card["new_arrival"] is not None
    email_id = card["event_key"].split("|")[0]
    arrivals = _get(api, "/ui/arrivals", as_of=DAY.isoformat())["items"]
    assert [(a["email_id"], a["kind"], a["n_events"]) for a in arrivals] == [(email_id, "delay", 1)]
    detail = _get(api, f"/ui/events/{card['key']}", as_of=DAY.isoformat())
    assert detail["key"] == card["key"]
    # the day before the email does not see it (replay rule)
    earlier = _get(api, "/ui/arrivals", as_of=(DAY - timedelta(days=1)).isoformat())["items"]
    assert earlier == []


def test_a_confirmation_email_with_a_pdf_becomes_a_confirmations_row(
    api: TestClient, package: Path, po: OpenLine, tmp_path: Path
) -> None:
    root, inbox = tmp_path / "root", tmp_path / "inbox"
    when = po.d_original.strftime("%d/%m/%Y")
    qty = f"{po.qty:g}"
    header = "Esempio Forniture Srl Via delle Prove 1 Paese di Esempio Documento di prova"
    pdf = make_pdf(
        [f"CONFERMA D'ORDINE\n{header}\n{header}\nVs. ordine {po.n}\n{po.item} {qty} PZ {when}"]
    )
    mail = FakeMail(
        "<conf-1@supplier.example.test>",
        SUPPLIER,
        f"Conferma d'ordine {po.n}",
        "In allegato la conferma.",
        at(DAY),
        pdfs=(("conferma_ordine.pdf", pdf),),
    )
    answer = {
        "documents": [
            {
                "doc_type": "order_confirmation",
                "supplier_doc_number": None,
                "innova_order_refs": [{"text": po.n, "label": "Vs. ordine"}],
                "lines": [
                    {"innova_item": po.item, "quantity_text": qty, "date_text": when,
                     "date_kind": "delivery"}
                ],
            }
        ]
    }  # fmt: skip
    _drop(inbox, "conf.eml", mail)
    with _listener(package, root, pdf_extractor=FakePdfExtractor(json.dumps(answer))) as listener:
        # the listener creates the (empty) store at start, so the list answers from day one
        assert _get(api, "/ui/confirmations", as_of=DAY.isoformat())["items"] == []
        listener.run(FolderSource(inbox, settle_s=0.0), once=True)
        runs = listener.store.counts()["agent_runs"]
    assert runs == 1  # the Intake agent's audit row (names and counts only)
    rows = _get(api, "/ui/confirmations", as_of=DAY.isoformat())["items"]
    assert len(rows) == 1, rows
    # compared against the PO (not left "to check"): the reading went through the real bridge
    assert rows[0]["section"] in ("matched", "mismatched") and rows[0]["reason"] is None
    arrivals = _get(api, "/ui/arrivals", as_of=DAY.isoformat())["items"]
    assert [a["kind"] for a in arrivals] == ["confirmation"]
    assert rows[0]["id"].split(":")[0] == arrivals[0]["email_id"]


def test_the_api_without_a_listener_is_unchanged(
    package: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_DIR", str(package))
    monkeypatch.setenv("LISTENER_ROOT", "")
    _clear_caches()
    events_api.clear_caches()
    client = TestClient(create_app())
    assert _get(client, "/ui/arrivals", as_of=DAY.isoformat()) == {
        "as_of": DAY.isoformat(),
        "available": False,
        "items": [],
    }
    events_api.clear_caches()


# ---- the CLI -------------------------------------------------------------------------------------
def test_cli_listen_once_on_the_synthetic_package(
    package: Path,
    po: OpenLine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATA_DIR", str(package))
    _clear_caches()
    inbox = tmp_path / "inbox"
    _drop(inbox, "delay.eml", _delay_mail(po))
    code = cli.main(
        ["listen", "--source", "folder", "--path", str(inbox), "--root", str(tmp_path / "r"),
         "--once"]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0
    counts = json.loads(out)
    assert counts["outcome_done"] == 1 and counts["kind_delay"] == 1
    assert po.n not in out and po.item not in out  # counts only, never a code


def test_cli_refuses_a_real_package_on_a_laptop(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real"
    shutil.copytree(package, real)
    manifest = real / cs.CONTRACT_DIR / "MANIFEST.json"
    data = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**data, "synthetic": False}))
    monkeypatch.setenv("DATA_DIR", str(real))
    _clear_caches()
    (tmp_path / "inbox").mkdir()
    code = cli.main(
        ["listen", "--path", str(tmp_path / "inbox"), "--root", str(tmp_path / "r"), "--once"]
    )
    assert code == 2
    assert not (tmp_path / "r").exists()


def test_dead_letters_listing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with ListenerStore(tmp_path / "r") as store:
        store.add_dead_letter("a-0001", 3, "provider_error:X", b"raw")
    assert cli.main(["listen", "--dead-letters", "--root", str(tmp_path / "r")]) == 0
    assert json.loads(capsys.readouterr().out) == {"dead_letters": 1, "keys": ["a-0001"]}


def test_published_model_never_holds_text(package: Path, po: OpenLine, tmp_path: Path) -> None:
    with _listener(package, tmp_path / "root", steps=[_delay_reading(po)]) as listener:
        listener.process(RawMail(mail_bytes(_delay_mail(po)), "x"), "folder")
    published = b"".join(p.read_bytes() for p in (tmp_path / "root" / "published").iterdir())
    for text in (b"slitta", b"Ritardo", b"supplier.example.test", b"ufficio"):
        assert text not in published


def test_received_at_is_the_listener_clock(package: Path, po: OpenLine, tmp_path: Path) -> None:
    stamp = datetime(2026, 11, 27, 9, 30)
    cfg = _cfg(tmp_path / "root")
    extractor = ScriptedExtractor([_delay_reading(po)])
    with Listener(
        cfg, package, synthetic=True, extractor=extractor, clock=lambda: stamp
    ) as listener:
        listener.process(RawMail(mail_bytes(_delay_mail(po)), "x"), "folder")
    _, arrivals = read_published(tmp_path / "root")
    assert arrivals[0]["received_at"] == stamp


# ---- fixes of the 28 Nov live test ---------------------------------------------------------------
def _dated_delay_mail(po: OpenLine, message_id: str, sent: date, new: date) -> FakeMail:
    return FakeMail(
        message_id=message_id,
        sender=SUPPLIER,
        subject=f"Ritardo consegna ordine {po.n}",
        body=f"Ordine {po.n}: la consegna slitta, nuova data di consegna {new:%d/%m/%Y}",
        sent=at(sent),
    )


def _dated_reading(po: OpenLine, new: date, event_type: str = "delay_notice") -> dict[str, Any]:
    lines = [line(order_number=po.n, item_code=po.item, quantity=po.qty, new_date=new.isoformat())]
    return reading(event_type, lines=lines)


def _published_event(root: Path, event_no: int, sent: date) -> None:
    email_id = f"m-{event_no:032x}"
    row = {"email_id": email_id, "line_no": 1, "sent_date": sent, "event_scope": "line"}
    with ListenerStore(root) as store:
        store.add_events(f"a-{event_no}", [row], [f"{email_id}|1"])
        store.add_arrival(
            {"arrival_key": f"a-{event_no}", "email_id": email_id, "source": "folder",
             "received_at": datetime(2026, 11, 28, 9, event_no), "triage_kind": "delay",
             "triage_rule": "delay_words", "kind": "delay"}
        )  # fmt: skip
        store.publish()


D1, D2 = date(2025, 6, 18), date(2025, 6, 19)


# bug 1: a day's cached run must go when that day gains one more event, not only on a new day
@pytest.mark.parametrize(
    ("first", "second", "dropped"),
    [
        ([D1], [D1], {D1}),  # one more event on a day that already had one
        ([D1], [D2], {D2}),  # a new day: the old day's run stays
        ([D1, D2], [D2, D1], {D1, D2}),  # both days gained one
    ],
    ids=["same-day", "new-day", "both-days"],
)
def test_sync_runs_drops_the_days_whose_events_changed(
    tmp_path: Path, first: list[date], second: list[date], dropped: set[date]
) -> None:
    root = tmp_path / "root"
    settings = Settings(listener_root=str(root))
    overlay.reset()
    try:
        for no, day in enumerate(first, 1):
            _published_event(root, no, day)
        runs: dict[Any, Any] = {(D1, "x"): 1, (D2, "x"): 2}
        assert overlay.sync_runs(settings, runs, {}) is True  # the first change drops all
        runs = {(D1, "x"): 1, (D2, "x"): 2}
        assert overlay.sync_runs(settings, runs, {}) is False  # VERSION unchanged: kept
        for no, day in enumerate(second, len(first) + 1):
            _published_event(root, no, day)
        assert overlay.sync_runs(settings, runs, {}) is True
        assert {k[0] for k in runs} == {D1, D2} - dropped
    finally:
        overlay.reset()


def test_a_second_delay_on_the_same_day_appears_without_a_restart(
    api: TestClient, package: Path, po: OpenLine, tmp_path: Path
) -> None:
    root, inbox = tmp_path / "root", tmp_path / "inbox"
    before = {c["key"] for c in _get(api, "/ui/events", as_of=DAY.isoformat())["items"]}

    def run_one(name: str, message_id: str, new: date) -> list[str]:
        _drop(inbox, name, _dated_delay_mail(po, message_id, DAY, new))
        with _listener(package, root, steps=[_dated_reading(po, new)]) as listener:
            listener.run(FolderSource(inbox, settle_s=0.0), once=True)
        items = _get(api, "/ui/events", as_of=DAY.isoformat())["items"]
        return sorted(c["key"] for c in items if c["key"] not in before)

    first = run_one("1.eml", "<same-day-1@supplier.example.test>", DAY + timedelta(days=22))
    assert first == [f"announced-{overlay.LISTENER_EVENT_ID_BASE + 1}"]  # the day run is cached
    second = run_one("2.eml", "<same-day-2@supplier.example.test>", DAY + timedelta(days=25))
    # the cached run of the day was dropped, so the second event of the same day shows
    assert second == [f"announced-{overlay.LISTENER_EVENT_ID_BASE + n}" for n in (1, 2)]


# bug 2: mail the package was built from, replayed through the listener, is one Today row
def _package_email(package: Path) -> tuple[str, date]:
    """A package email with delay events: its id and send day."""
    rows = pq.read_table(package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).to_pylist()
    email = sorted(rows, key=lambda r: (r["sent_date"], str(r["email_id"])))[len(rows) // 2]
    return str(email["email_id"]), email["sent_date"]


@pytest.mark.parametrize(
    ("mapped", "day_shift", "new_rows"),
    [
        (True, 0, 0),  # the package holds the message: left to the package
        (False, 0, 1),  # no email_ids table: handled as new live mail, as before
        (True, 1, 1),  # the Message-ID reused on another day: another message
    ],
    ids=["held-by-package", "no-map", "reused-id-other-day"],
)
def test_a_replayed_package_email_is_one_today_row(
    package: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mapped: bool,
    day_shift: int,
    new_rows: int,
) -> None:
    copy = tmp_path / "package"
    shutil.copytree(package, copy)
    email_id, day = _package_email(copy)
    message_id = "<replayed-1@supplier.example.test>"
    if mapped:
        table = pa.Table.from_pylist(
            [{"email_id": email_id, "message_key": email_id_for(message_id)}],
            schema=cs.EMAIL_IDS.schema,
        )
        replace_table(copy, cs.EMAIL_IDS.name, table)
    root = tmp_path / "root"
    monkeypatch.setenv("DATA_DIR", str(copy))
    monkeypatch.setenv("LISTENER_ROOT", str(root))
    _clear_caches()
    events_api.clear_caches()
    overlay.reset()
    try:
        client = TestClient(create_app())
        sent = day + timedelta(days=day_shift)
        po = open_po_line(copy, sent)
        new = sent + timedelta(days=30)
        before = {c["key"] for c in _get(client, "/ui/events", as_of=sent.isoformat())["items"]}
        mail = _dated_delay_mail(po, message_id, sent, new)
        with _listener(copy, root, steps=[_dated_reading(po, new)]) as listener:
            outcome = listener.process(RawMail(mail_bytes(mail), "replay.eml"), "folder")
        assert outcome.n_events == 1  # the listener builds its event either way
        rows, _ = read_published(root)
        assert {r["message_key"] for r in rows} == {email_id_for(message_id)}
        after = _get(client, "/ui/events", as_of=sent.isoformat())["items"]
        assert len([c for c in after if c["key"] not in before]) == new_rows
    finally:
        events_api.clear_caches()
        overlay.reset()


# bug 3: a rule-triaged delay loses its highlight only when its reading says it is no delay
# (nor a confirmation) AND it gave no event and no document
@pytest.mark.parametrize(
    ("event_type", "confidence", "with_line", "kind", "n_events"),
    [
        ("solicitation", "high", False, "other", 0),  # no delay by the reading, nothing came of it
        ("other", "medium", False, "other", 0),
        ("solicitation", "low", False, "delay", 0),  # an unsure reading (the fake one): kept
        ("delay_notice", "high", False, "delay", 0),  # a delay by the reading (not linked): kept
        ("delay_notice", "high", True, "delay", 1),
        ("solicitation", "high", True, "delay", 1),  # an event keeps it, whatever the type
        ("order_confirmation", "high", False, "delay", 0),  # a confirmation reading: kept
    ],
)
def test_a_rule_delay_takes_the_reading_only_when_nothing_came_of_it(
    package: Path,
    po: OpenLine,
    tmp_path: Path,
    event_type: str,
    confidence: str,
    with_line: bool,
    kind: str,
    n_events: int,
) -> None:
    new = DAY + timedelta(days=22)
    answer = _dated_reading(po, new, event_type) if with_line else reading(event_type)
    answer = {**answer, "confidence": confidence}
    root = tmp_path / "root"
    mail = _dated_delay_mail(po, "<rule-delay@supplier.example.test>", DAY, new)
    with _listener(package, root, steps=[answer]) as listener:
        outcome = listener.process(RawMail(mail_bytes(mail), "x"), "folder")
    assert (outcome.rule, outcome.kind, outcome.n_events) == ("delay_words", kind, n_events)
    _, arrivals = read_published(root)
    assert [a["kind"] for a in arrivals] == ([] if kind == "other" else [kind])
