"""The mail listener service: one new email in, its delay events / confirmation checks out, as it
arrives (docs/reference/mail-listener.md §2).

Per message (`Listener.process`), with the existing steps:
1. parse (`mailbox.parse_message`, PDFs read) and key it (`listener_store.arrival_key`); a key
   already finished is a no-op (idempotent), a dead letter is skipped unless retried;
2. store it in the mail store (first copy wins);
3. triage (`steps/s01_email_in/triage.py`): delay / confirmation / other / unsure. `other` is
   stored, counted and never highlighted;
4. delay, confirmation or unsure, with an extractor: the v3 reading (`extract._read_and_store`,
   the nightly's prompt, schema and cleaning) into the readings store; an unsure email takes the
   reading's event type as its kind. Then `build_delay_events` over the stores as of the
   email's day (only earlier mail informs the links) and the rows of THIS email go to the
   listener's `events`. A rule-triaged delay whose confident reading says it is neither a delay
   nor a confirmation becomes `other` when it gave no event and no document;
5. confirmation with own PDFs and a PDF extractor: the Intake agent (`read_confirmation`) into
   the confirmations store, then `run_confirmations` as of the email's day;
6. one `arrivals` row and the published read model (`ListenerStore.publish`): the API reloads it.

A failure is retried `max_attempts` times with a doubling wait (`backoff_s`); then the message
is a dead letter (its raw bytes under `<root>/dead/`). Every try is an `attempts` row. Logs and
rows carry counts, hashes and class names, never a subject, body, address or code.

The engine itself is not run here: the API runs it for the new events only, at the email's day
(`overlay.py`), and the published VERSION tells it to drop the cached day runs.
"""

import json
import logging
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email import message_from_bytes, policy
from email.message import Message
from pathlib import Path
from typing import Any

from innova_agent.agents.base import AgentResult
from innova_agent.agents.intake import IntakeAgent, IntakeInput
from innova_agent.listener.config import ListenerConfig
from steps.confirmations.read import select_pdfs
from steps.s01_email_in.listener_store import MESSAGE_KEY, ListenerStore, arrival_key
from steps.s01_email_in.mail_store import (
    MailStore,
    email_id_for,
    normal_message_id,
    rome_date,
    thread_key,
    utc_naive,
)
from steps.s01_email_in.mailbox import MailMessage, parse_message
from steps.s01_email_in.sources import MailSource, RawMail
from steps.s01_email_in.triage import TriageInput, TriageResult, kind_of_reading, triage
from steps.s02_delay_event.extract import _Job, _read_and_store, _ReadingsSink
from steps.s02_delay_event.llm_v3 import PROMPT_VERSION, SYSTEM
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.confirmations_nightly import CHECK_VERSION, run_confirmations
from steps.s03_po_line.confirmations_store import FILE as CONFIRMATIONS_FILE
from steps.s03_po_line.confirmations_store import ConfirmationsStore
from steps.s03_po_line.delay_events import build_delay_events
from steps.s03_po_line.link import PackageIndex
from steps.s03_po_line.store_inputs import StoreEventInputs
from steps.shared.contract import schema as cs
from steps.shared.engine.keys import event_key_of
from steps.shared.llm.provider import JsonExtractor, PdfJsonExtractor
from steps.shared.nightly.config import ExtractConfig, MailboxConfig
from steps.shared.stores.current import resolve_data_dir

log = logging.getLogger("innova_agent.listener")

RUN_ID = "listener"

Row = dict[str, Any]


class RetryableError(RuntimeError):
    """This try failed for a reason a later try may not have (provider down, a reading that did
    not parse, a store busy). The message is a reason code, never email content."""


@dataclass(frozen=True)
class Outcome:
    status: str  # done | already_done | dead_letter | skipped_dead
    arrival_key: str
    email_id: str | None = None
    kind: str | None = None
    rule: str | None = None
    n_events: int = 0
    n_documents: int = 0
    attempts: int = 0


@dataclass
class _StoreAudit:
    """`AgentAudit` into the listener store (names, counts, hashes: `audit_details`)."""

    store: ListenerStore
    arrival: str
    rows: list[str] = field(default_factory=list)

    def record(self, result: AgentResult[Any], entity_id: str) -> None:
        self.store.add_agent_run(self.arrival, result.agent, entity_id, result.audit_details())
        self.rows.append(entity_id)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _is_pdf(part: Message) -> bool:
    name = (part.get_filename() or "").lower()
    return part.get_content_type() == "application/pdf" or name.endswith(".pdf")


def own_pdf_bytes(raw: bytes) -> dict[str, bytes]:
    """File name -> bytes of the email's OWN PDFs (not those inside a forwarded email), the
    names `attachments.pdf_attachments` gives them."""
    msg = message_from_bytes(raw, policy=policy.default)
    out: dict[str, bytes] = {}

    def walk(part: Message, forwarded: bool) -> None:
        if part.is_multipart():
            inner = forwarded or part.get_content_type() == "message/rfc822"
            for sub in part.get_payload():
                if isinstance(sub, Message):
                    walk(sub, inner)
            return
        if not forwarded and _is_pdf(part):
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                out.setdefault(str(part.get_filename() or "attachment.pdf"), payload)

    walk(msg, False)
    return out


class Listener:
    """See the module doc. Use as a context manager."""

    def __init__(
        self,
        cfg: ListenerConfig,
        data_dir: Path | None,
        *,
        synthetic: bool,
        extractor: JsonExtractor | None = None,
        pdf_extractor: PdfJsonExtractor | None = None,
        provider_kind: str = "fake",
        triage_only: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not triage_only and data_dir is None:
            raise ValueError("the listener needs DATA_DIR (the package) unless triage only")
        self.cfg = cfg
        self.data_dir = data_dir
        self.synthetic = synthetic
        self.triage_only = triage_only
        self.extractor = None if triage_only else extractor
        self.pdf_extractor = None if triage_only else pdf_extractor
        self._sleep = sleep
        self._clock = clock
        cfg.root.mkdir(parents=True, exist_ok=True)
        self.mail = MailStore(cfg.root / "mail.duckdb")
        self.readings = ReadingsStore(cfg.root / "readings.duckdb")
        self.store = ListenerStore(cfg.root)
        if not triage_only:
            # created now, so the Confirmations list (CONFIRMATIONS_STORE) answers before the
            # first confirmation arrives; opened per message after this (the API reads it too)
            ConfirmationsStore(cfg.root / CONFIRMATIONS_FILE).close()
        self.own = frozenset(d.lower() for d in cfg.own_domains)
        self.suppliers = frozenset(d.lower() for d in cfg.supplier_domains)
        model = extractor.model if extractor is not None else "none"
        self.key = ReadingKey(provider_kind, model, PROMPT_VERSION)
        system = cfg.system_prompt_file.read_text("utf-8") if cfg.system_prompt_file else SYSTEM
        self._extract_cfg = ExtractConfig(
            mailbox=MailboxConfig(kind="maildir", path=cfg.root),
            provider=provider_kind if provider_kind in ("fake", "ollama", "haiku") else "fake",
            model=model,
            timeout_s=cfg.timeout_s,
            own_domains=tuple(sorted(self.own)),
            readings="v2",
            since=date(2000, 1, 1),  # the listener is bounded by arrival, not by a night
            run_id=RUN_ID,
            linking=cfg.linking,
            sender=cfg.sender,
            pdf_max_pages=cfg.pdf_max_pages,
        )
        self._system = system
        self._index_key: tuple[str, float] | None = None
        self._index: PackageIndex | None = None
        self.counts: Counter[str] = Counter()

    def close(self) -> None:
        for store in (self.mail, self.readings, self.store):
            store.close()

    def __enter__(self) -> "Listener":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- the package (ERP freshness: reloaded when the package changes) --------------------------
    def _package(self) -> Path:
        assert self.data_dir is not None  # noqa: S101 - checked in __init__
        return resolve_data_dir(self.data_dir)  # the nightly's `current` in either form

    def package_index(self) -> PackageIndex:
        package = self._package()
        manifest = package / cs.CONTRACT_DIR / "MANIFEST.json"
        stamp = (str(package), manifest.stat().st_mtime if manifest.exists() else -1.0)
        if self._index is None or stamp != self._index_key:
            self._index = PackageIndex.load(package, self.cfg.linking)
            self._index_key = stamp
            self.counts["package_loaded"] += 1
        return self._index

    # ---- one message -----------------------------------------------------------------------------
    def process(self, mail: RawMail, source: str, *, retry_dead: bool = False) -> Outcome:
        msg = parse_message(
            mail.raw, sender=self.cfg.sender, read_pdfs=True, max_pages=self.cfg.pdf_max_pages
        )
        key = arrival_key(msg)
        if self.store.done(key):
            self.counts["already_done"] += 1
            return Outcome("already_done", key)
        if self.store.dead(key) and not retry_dead:
            self.counts["skipped_dead"] += 1
            return Outcome("skipped_dead", key)
        error: str | None = None
        first = self.store.attempts(key) + 1
        for attempt in range(first, first + self.cfg.max_attempts):
            started = time.monotonic()
            try:
                outcome = self._handle(msg, mail, key, source)
            except Exception as exc:  # recorded by class / reason code, retried, then dead letter
                error = str(exc) if isinstance(exc, RetryableError) else type(exc).__name__
                self.store.add_attempt(key, attempt, "failed", error, time.monotonic() - started)
                self.counts["attempt_failed"] += 1
                log.warning("listener: try failed", extra={"arrival": key, "error": error})
                if attempt < first + self.cfg.max_attempts - 1:
                    self._sleep(self.cfg.backoff_s * 2 ** (attempt - first))
                continue
            self.store.add_attempt(key, attempt, "ok", None, time.monotonic() - started)
            self.store.publish()
            self.counts[f"kind_{outcome.kind}"] += 1
            return Outcome(**{**outcome.__dict__, "attempts": attempt - first + 1})
        self.store.add_dead_letter(key, self.cfg.max_attempts, error, mail.raw)
        self.counts["dead_letter"] += 1
        log.error("listener: dead letter", extra={"arrival": key, "error": error})
        return Outcome("dead_letter", key, attempts=self.cfg.max_attempts)

    def _store_mail(self, msg: MailMessage) -> str:
        added = self.mail.add(msg, RUN_ID)
        if added is not None:
            self.counts["mail_added"] += 1
            return added
        stored = self.mail.email_ids().get(normal_message_id(msg.message_id))
        if stored is None:
            raise RetryableError("mail_store_no_id")
        self.counts["mail_known"] += 1
        return stored

    def _triage(self, msg: MailMessage, email_id: str) -> TriageResult:
        sent = utc_naive(msg.sent_at) if msg.sent_at else None
        thread = thread_key(msg.thread_id) or email_id
        domain = (msg.sender_domain or "").lower()
        return triage(
            TriageInput(
                subject=msg.subject,
                body=msg.body,
                sender_domain=domain,
                own_domains=self.own,
                pdfs=msg.attachments,
                thread_highlighted=self.store.thread_highlighted(thread, sent),
                known_supplier=domain in self.suppliers
                or self.store.known_sender(msg.sender_key, sent),
            )
        )

    def _handle(self, msg: MailMessage, mail: RawMail, key: str, source: str) -> Outcome:
        email_id = self._store_mail(msg)
        found = self._triage(msg, email_id)
        kind, paths = found.kind, set(found.paths)
        counts: Counter[str] = Counter()
        n_events = n_documents = 0
        read: Row | None = None
        if msg.sent_at is None:
            counts["undated"] += 1  # cannot be placed in time: stored, not read
        elif kind != "other" and not self.triage_only:
            sent_day = rome_date(msg.sent_at)
            if self.extractor is not None:
                read = self._read(msg, email_id, counts)
                event_type = str(read["event_type"]) if read is not None else None
                if found.kind == "unsure":
                    kind = kind_of_reading(event_type)
                    if kind == "confirmation":
                        paths.add("confirmation")
                if kind in ("delay", "confirmation"):
                    n_events = self._delay_events(key, msg, email_id, sent_day, counts)
            if "confirmation" in paths:
                n_documents = self._confirm(msg, mail, key, email_id, sent_day, counts)
            if (
                found.kind == "delay"
                and n_events == 0
                and n_documents == 0
                and read is not None
                and read.get("confidence") in ("high", "medium")
                and kind_of_reading(str(read["event_type"])) == "other"
            ):
                # the delay words fired, but a confident reading says it is neither a delay nor
                # a confirmation and nothing came of it: not highlighted (decisions.md, 28 Nov).
                # An event or a document keeps the highlight; so does a low-confidence reading
                # (the fake provider's empty one among them).
                kind = "other"
                counts["delay_not_by_reading"] += 1
        self.store.add_arrival(
            {
                "arrival_key": key,
                "email_id": email_id,
                "source": source,
                "ref_hash": mail.ref_hash,
                "received_at": self._clock(),
                "sent_at": utc_naive(msg.sent_at) if msg.sent_at else None,
                "sent_date": rome_date(msg.sent_at) if msg.sent_at else None,
                "thread_id": thread_key(msg.thread_id) or email_id,
                "sender_key": msg.sender_key,
                "triage_kind": found.kind,
                "triage_rule": found.rule,
                "kind": kind,
                "paths": ",".join(sorted(paths)),
                "n_events": n_events,
                "n_documents": n_documents,
                "counts_json": _counts_json(counts),
                "run_id": RUN_ID,
            }
        )
        self.counts.update(counts)
        return Outcome("done", key, email_id, kind, found.rule, n_events, n_documents)

    # ---- the delay path --------------------------------------------------------------------------
    def _thread_context(self, msg: MailMessage, email_id: str) -> dict[str, list[MailMessage]]:
        """The stored earlier messages of the email's thread, as `extract._context` reads them
        (no PDFs: the v3 prompt is body only)."""
        if msg.sent_at is None:
            return {}
        thread = thread_key(msg.thread_id) or email_id
        earlier = [
            MailMessage(
                message_id=s.message_id,
                thread_id=msg.thread_id,
                sent_at=s.sent_at,
                sender_domain=s.sender_domain,
                subject=s.subject,
                body=s.body,
                sender_key=s.sender_key,
            )
            for s in self.mail.dated_until(rome_date(msg.sent_at))
            if s.thread_id == thread and s.email_id != email_id
        ]
        return {msg.thread_id: earlier}

    def _read(self, msg: MailMessage, email_id: str, counts: Counter[str]) -> Row | None:
        """The v3 reading's stored row (read now, or the stored one). Raises RetryableError when
        the provider failed or the reading was stored as failed."""
        assert self.extractor is not None  # noqa: S101 - the caller checks
        if email_id not in self.readings.done_ids(self.key):
            job = _Job(
                self._extract_cfg,
                self.extractor,
                self._system,
                PROMPT_VERSION,
                self.package_index(),
                self._thread_context(msg, email_id),
                self.own,
            )
            sink = _ReadingsSink(self.readings, self.key, {msg.message_id: email_id}, RUN_ID)
            attempt = self.readings.attempts(self.key).get(email_id, 0) + 1
            step: Counter[str] = Counter()
            failure = _read_and_store(job, sink, msg, attempt, step)
            counts.update({f"read_{k}": v for k, v in step.items()})
            if failure is not None:
                raise RetryableError(failure.reason)  # provider error: nothing stored
            if step["failed"]:
                raise RetryableError("reading_failed")
        row = next((r for r in self.readings.latest(self.key) if r["message_id"] == email_id), None)
        return row

    def _delay_events(
        self, key: str, msg: MailMessage, email_id: str, day: date, counts: Counter[str]
    ) -> int:
        """This email's `delay_events` rows, linked over the stored mail of its day (earlier
        mail only informs the links: the builder is chronological). Each row also carries the
        email's `message_key` (a hash of its Message-ID, null without one), so the API leaves
        an email the package already holds to the package (overlay.py)."""
        inputs = StoreEventInputs(self.mail, self.readings, self.key).emails(day)
        result = build_delay_events(
            inputs,
            self.package_index(),
            self.cfg.linking,
            self.cfg.sender,
            own_domains=self.own,
        )
        mid = normal_message_id(msg.message_id)
        message_key = email_id_for(mid) if mid else None
        rows = [{**r, MESSAGE_KEY: message_key} for r in result.events if r["email_id"] == email_id]
        added = self.store.add_events(key, rows, [event_key_of(r) for r in rows])
        counts["delay_events"] += len(rows)
        counts["delay_events_new"] += added
        return len(rows)

    # ---- the confirmation path -------------------------------------------------------------------
    def _confirm(
        self,
        msg: MailMessage,
        mail: RawMail,
        key: str,
        email_id: str,
        day: date,
        counts: Counter[str],
    ) -> int:
        if self.pdf_extractor is None:
            counts["confirmation_reader_unavailable"] += 1
            return 0
        pdfs = select_pdfs(msg.attachments, own_pdf_bytes(mail.raw))
        if not pdfs:
            counts["confirmation_no_pdf"] += 1
            return 0
        store_path = self.cfg.root / CONFIRMATIONS_FILE
        with ConfirmationsStore(store_path) as store:
            already = email_id in store.read_email_ids()
        if not already:
            agent = IntakeAgent(self.pdf_extractor, _StoreAudit(self.store, key))
            reading = agent.run(IntakeInput(pdfs, day, self.cfg.timeout_s)).output
            if reading.status == "extractor_error":
                raise RetryableError("confirmation_extractor_error")  # not stored: try again
            with ConfirmationsStore(store_path) as store:
                store.insert_reading(
                    email_id, day, reading, source="listener", synthetic=self.synthetic
                )
        checked = run_confirmations(
            store_path, self._package(), day, run_id=RUN_ID, synthetic=self.synthetic
        )
        counts["confirmation_checked"] += int(checked.get("checked_now", 0))
        with ConfirmationsStore(store_path) as store:
            rows = [r for r in store.latest_checks(day, CHECK_VERSION) if r["email_id"] == email_id]
        counts["confirmation_documents"] += len(rows)
        return len(rows)

    # ---- the loop --------------------------------------------------------------------------------
    def run(
        self,
        source: MailSource,
        *,
        once: bool = False,
        retry_dead: bool = False,
        stop: Callable[[], bool] = lambda: False,
    ) -> Counter[str]:
        """Poll `source` and process every message, in send order within a batch. `once`: one
        poll (a replay: until the source is exhausted)."""
        while not stop():
            batch = source.poll()
            for mail in batch:
                outcome = self.process(mail, source.kind, retry_dead=retry_dead)
                self.counts[f"outcome_{outcome.status}"] += 1
            if source.exhausted or (once and not _replay(source)):
                break
            if not batch:
                self._sleep(self.cfg.poll_s)
        return self.counts


def _replay(source: MailSource) -> bool:
    return source.kind == "mbox"


def _counts_json(counts: Counter[str]) -> str:
    return json.dumps(dict(sorted(counts.items())))
