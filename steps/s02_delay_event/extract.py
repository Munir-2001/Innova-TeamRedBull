# Step 2 · Delay event: asks the LLM to read each new email and stores the reading, insert-only.
# Input -> output: new messages + package index -> readings and cleaned lines in the extraction
#   store.
# Called by: innova_agent/nightly/runner.py (make nightly STEPS=extract).
"""Step 2, `extract`: the v3 LLM reading of new emails, insert-only into the extraction store.

Per email not yet read (by message-id): the user prompt of silver's `llm_v3.py` (email date,
subject, up to two earlier thread messages as context, the cut body), one `extract_json` call
through the provider interface with the v3 JSON schema, pydantic validation, the per-line
cleaning of `build_delay_events.py` and the PO-line candidates from the contract package.

With `extract.read_pdfs` (prompt v3pdf, off by default until the pilot is scored) the prompt
also carries the PDFs of step 01: the email's own, most relevant first, then those of a forwarded
email (context), and those of the earlier thread messages (context). Dates are confirmed against
the body (`explicit`) or the email's own PDFs (`explicit_pdf`), never against context; with
`linking.quoted_dates`, also against the email's own quoted / forwarded blocks when the new
part does not hold the date (`explicit_quoted` / `confirmed_quoted`, never a block Innova
wrote). The mailbox is then read twice: once without PDFs, then the PDFs of the selected
emails and their context. One email = one transaction. A failure is stored with a reason code
and retried on the next run up to `max_attempts`. Bodies, subjects and senders never go to logs
or error codes: counts only.

With `extract.provider: haiku` the runner hands in the cloud provider (same prompt, schema and
cleaning). A model stop on one email (`model_stop:refusal`, `max_tokens`, `stop:<code>`) is that
email's failure, stored at once; an API error stays a provider error. `ctx_full` is null there
(it is about Ollama's window); `tokens_in` / `tokens_out` are stored with `readings: v2`.

With `extract.readings: v2` the step writes our own stores under `stores.root` instead of the
extraction store: every parsed message dated on or before `as_of` (or undated) goes into the mail
store (first copy wins; a message reusing another's Message-ID is stored apart; with
`read_pdfs` after the PDF pass, so a read email keeps its own PDF text; later mail waits for
its night), and each reading into the readings store under the key
(provider, model, v3 | v3pdf) with `message_id` = the mail store's `email_id`. "Already read" is
per key. The link columns and candidates are not stored there: the `events` step links.
"""

import hashlib
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from steps.s01_email_in.attachments import PdfText, own_pdf_text, relevance
from steps.s01_email_in.mail_store import (
    MailStore,
    email_id_for,
    normal_message_id,
    thread_key,
    utc_naive,
    variant_email_id,
)
from steps.s01_email_in.mailbox import MailMessage, iter_messages
from steps.s02_delay_event.clean import CleanLine, clean_date, clean_line
from steps.s02_delay_event.llm_v3 import (
    FORWARDED,
    N_CTX,
    PROMPT_VERSION,
    PROMPT_VERSION_PDF,
    SCHEMA,
    SYSTEM,
    Attachment,
    Context,
    V3Reading,
    cut,
    quoted_blocks,
    system_prompt,
    user_prompt,
)
from steps.s02_delay_event.readings_store import LINE_COLUMNS, ReadingKey, ReadingsStore
from steps.s02_delay_event.store import ExtractionStore, Row
from steps.s02_delay_event.thread_context import (
    EarlierLine,
    EarlierReading,
    ctx_prompt_version,
    ctx_system_prompt,
    ctx_user_prompt,
    drop_unsupported_dates,
    second_pass_reason,
)
from steps.s03_po_line.link import PackageIndex, candidates, qty_scope
from steps.shared.contract import schema as cs
from steps.shared.llm.haiku import HaikuProvider
from steps.shared.llm.provider import FakeProvider, JsonExtractor, OllamaProvider
from steps.shared.nightly.config import ExtractConfig

log = logging.getLogger("steps.s02_delay_event.extract")
USABLE_CONFIDENCE = frozenset({"high", "medium"})
MAX_ERROR_FIELDS = 5


class ExtractError(RuntimeError):
    """The step cannot read tonight (the provider is down): the night fails and `current` stays.
    The emails it could not read are not stored, so the next run reads them again. Timeouts of a
    provider proven alive are not this error: they are stored as the emails' failures (see
    `_store_timeouts_or_fail`). The message holds the model name and counts only."""


class ReadingError(Exception):
    """One email could not be read; `reason` is a code without any email content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ExtractResult:
    counts: dict[str, int]


def build_extractor(cfg: ExtractConfig) -> JsonExtractor:
    """`provider: ollama` uses the local server (silver, GPU free), `fake` the fake. The cloud
    provider is never built here: only the nightly runner builds it, through the cloud guard
    (`runner.require_cloud`), so no other value can fall back to the fake and store empty
    readings as read."""
    if cfg.provider == "ollama":
        return OllamaProvider(cfg.ollama_url, cfg.model, cfg.timeout_s, num_ctx=cfg.context_window)
    if cfg.provider == "fake":
        return FakeProvider()
    raise ExtractError(
        "extract.provider haiku is built by the nightly runner through the cloud guard"
    )


def context_key(cfg: ExtractConfig, provider: JsonExtractor) -> ReadingKey:
    """The key the thread-context readings are stored under: never the first pass's, so a v3
    or v3pdf reading stays comparable and "already read" stays per key."""
    name = "haiku" if isinstance(provider, HaikuProvider) else "fake"
    return ReadingKey(name, provider.model, ctx_prompt_version(cfg.read_pdfs))


def reading_key(cfg: ExtractConfig) -> ReadingKey:
    """The key the nightly's own readings are stored under (`readings: v2`)."""
    return ReadingKey(
        cfg.provider, cfg.model, PROMPT_VERSION_PDF if cfg.read_pdfs else PROMPT_VERSION
    )


class _Store(Protocol):
    """Where readings go: the extraction store (legacy) or `_ReadingsSink` (v2)."""

    def done_ids(self) -> set[str]: ...
    def attempts(self) -> dict[str, int]: ...
    def insert_reading(self, run: Row, lines: list[Row], candidates: list[Row]) -> None: ...
    def insert_failure(self, run: Row) -> None: ...
    def counts(self) -> dict[str, int]: ...


class _ReadingsSink:
    """The readings store behind the extraction store's methods (`readings: v2`): rows keyed
    by the mail store's `email_id` and the reading key; message-ids in, message-ids out."""

    def __init__(
        self, readings: ReadingsStore, key: ReadingKey, ids: dict[str, str], run_id: str
    ) -> None:
        self._readings, self._key, self._ids, self._run_id = readings, key, ids, run_id

    def done_ids(self) -> set[str]:
        done = self._readings.done_ids(self._key)
        return {mid for mid, eid in self._ids.items() if eid in done}

    def attempts(self) -> dict[str, int]:
        tried = self._readings.attempts(self._key)
        return {mid: tried[eid] for mid, eid in self._ids.items() if eid in tried}

    def _keyed(self, run: Row) -> Row:
        return {
            **run,
            "run_id": self._run_id,
            "message_id": self._ids[run["message_id"]],
            "provider": self._key.provider,
            "model": self._key.model,
            "prompt_version": self._key.prompt_version,
            "thread_id": thread_key(run["thread_id"]),
        }

    def insert_reading(self, run: Row, lines: list[Row], candidates: list[Row]) -> None:
        keyed = self._keyed(run)
        ids = {c: keyed[c] for c in ("run_id", "message_id", "provider", "model")}
        ids |= {"prompt_version": keyed["prompt_version"], "attempt": keyed["attempt"]}
        # the cleaned item as the model gave it, not the catalogue-fixed one: fixing is linking
        rows = [
            {**{c: line.get(c) for c in LINE_COLUMNS}, **ids, "item": line["item_raw"]}
            for line in lines
        ]
        self._readings.insert_reading(keyed, rows)

    def insert_failure(self, run: Row) -> None:
        self._readings.insert_failure(self._keyed(run))

    def counts(self) -> dict[str, int]:
        return self._readings.counts()

    def earlier(self, message_id: str) -> EarlierReading | None:
        """The stored facts of a message's successful reading under this key, or None (not read
        yet, failed, Innova's own mail)."""
        eid = self._ids.get(message_id)
        run = self._readings.reading(self._key, eid) if eid else None
        if run is None or eid is None:
            return None
        lines = tuple(
            EarlierLine(ln["order_number"], ln["item"], ln["old_date"], ln["new_date"])
            for ln in self._readings.lines(self._key, eid)
        )
        orders = json.loads(run["order_numbers"]) if run["order_numbers"] else []
        return EarlierReading(run["sent_date"], tuple(str(o) for o in orders), lines)


def _email_ids(mail: MailStore, messages: list[MailMessage]) -> dict[str, str]:
    """Message key -> `email_id`: the stored copy's with that Message-ID and send time
    (imported mail keeps the export's id), else the id `MailStore.add` gives new mail
    (`_add_mail` sets the id it gave)."""
    stored = mail.ids_by_message_id_and_time()
    held = {mid for mid, _ in stored}
    ids: dict[str, str] = {}
    for m in messages:
        mid = normal_message_id(m.message_id)
        known = stored.get((mid, utc_naive(m.sent_at) if m.sent_at else None))
        if known is not None:
            ids[m.key] = known
        elif m.variant or mid in held:
            ids[m.key] = variant_email_id(m)
        else:
            ids[m.key] = email_id_for(m.message_id)
    return ids


def _add_mail(
    mail: MailStore,
    messages: list[MailMessage],
    as_of: date,
    run_id: str,
    counts: Counter[str],
    ids: dict[str, str] | None = None,
) -> None:
    """Store the mail of `as_of`; `ids` (the readings sink's map) takes the id each message
    got, so a read of a shared Message-ID is keyed on the row actually stored."""
    for msg in messages:
        if msg.sent_date is not None and msg.sent_date > as_of:
            counts["mail_deferred_after_as_of"] += 1  # stored on its night, with its PDFs
            continue
        email_id = mail.add(msg, run_id)
        if email_id is None:
            counts["mail_known"] += 1
            email_id = mail.stored_id(msg)
        else:
            counts["mail_added"] += 1
        if ids is not None and email_id is not None:
            ids[msg.key] = email_id


def _identity(msg: MailMessage) -> tuple[str, datetime | None, str]:
    return msg.message_id, msg.sent_at, msg.sender_key


def _unique(messages: Iterable[MailMessage]) -> list[MailMessage]:
    """One entry per message: a repeated copy (same Message-ID, send time and sender) is
    dropped; another message reusing a Message-ID seen before gets a `variant`, so its key
    differs (supplier systems reuse ids, 26 Nov)."""
    seen: set[tuple[str, datetime | None, str]] = set()
    used: set[str] = set()
    out: list[MailMessage] = []
    for msg in messages:
        if _identity(msg) in seen:
            continue
        seen.add(_identity(msg))
        if msg.message_id in used:
            msg = replace(msg, variant=variant_email_id(msg)[2:18])
        used.add(msg.message_id)
        out.append(msg)
    return out


def _threads(messages: list[MailMessage]) -> dict[str, list[MailMessage]]:
    threads: dict[str, list[MailMessage]] = {}
    for msg in messages:
        threads.setdefault(msg.thread_id, []).append(msg)
    return threads


def _attachment_text(pdf: PdfText) -> str:
    if pdf.status == "ok":
        return pdf.text
    if pdf.status == "too_many_pages":
        return f"[not read: {pdf.n_pages} pages]"
    return "[unreadable]"


def _attached(pdfs: tuple[PdfText, ...]) -> list[Attachment]:
    """The prompt's attachments: the email's own first, then forwarded ones (labelled context),
    each group most relevant first (confirmations and delivery notes before drawings)."""
    ranked = sorted(pdfs, key=lambda p: (p.origin != "own", -relevance(p)))
    return [
        (
            p.filename + (FORWARDED if p.origin == "forwarded" else ""),
            p.n_pages,
            _attachment_text(p),
        )
        for p in ranked
    ]


def _earlier(sent: datetime, thread: list[MailMessage]) -> list[MailMessage]:
    """The N_CTX earlier messages of the same thread, most recent first (silver's CTX_SQL)."""
    earlier = [m for m in thread if m.sent_at is not None and m.sent_at < sent]
    earlier.sort(key=lambda m: m.sent_at or sent, reverse=True)
    return earlier[:N_CTX]


def _context(sent: datetime, thread: list[MailMessage], own: frozenset[str]) -> list[Context]:
    """Earlier thread messages with their attachments (Innova's own PO PDF included)."""
    return [
        (
            m.sent_date or sent.date(),
            m.sender_domain in own,
            m.body,
            _attached(m.attachments),
        )
        for m in _earlier(sent, thread)
    ]


def _with_pdfs(
    cfg: ExtractConfig, messages: list[MailMessage], todo: list[MailMessage]
) -> list[MailMessage]:
    """Second pass over the mailbox: the PDFs of the emails to read and of their thread context
    only (reading every PDF of the mailbox every night would be wasted work)."""
    if not todo:
        return messages
    threads = _threads(messages)
    need = {_identity(m) for m in todo}
    for m in todo:
        if m.sent_at is not None:
            need |= {_identity(c) for c in _earlier(m.sent_at, threads.get(m.thread_id, []))}
    # the mailbox selects by Message-ID only: a shared id reads the PDFs of all its messages
    wanted = {mid for mid, _, _ in need}
    pdfs = {
        _identity(m): m.attachments
        for m in iter_messages(
            cfg.mailbox, read_pdfs=wanted.__contains__, max_pages=cfg.pdf_max_pages
        )
        if _identity(m) in need
    }
    return [replace(m, attachments=pdfs.get(_identity(m), ())) for m in messages]


def _parse(raw: str) -> V3Reading:
    try:
        data = json.loads(raw)
    except ValueError:
        raise ReadingError("invalid_json") from None
    try:
        return V3Reading.model_validate(data)
    except ValidationError as exc:
        fields = [
            f"{'.'.join(str(p) for p in e['loc'])}/{e['type']}"
            for e in exc.errors()[:MAX_ERROR_FIELDS]
        ]
        raise ReadingError("invalid_output:" + ",".join(fields)) from None


def _line_rows(
    base: Row, reading: V3Reading, cleaned: CleanLine, index: PackageIndex, sent: date
) -> tuple[Row, list[Row]]:
    item, how = index.fix_item(cleaned.item)
    found = candidates(
        index,
        item=item,
        order_n=cleaned.order_n,
        order_years=cleaned.order_years,
        quantity=cleaned.quantity,
        old_date=cleaned.old_date,
        sent=sent,
    )
    pick = found[0] if found else None
    scope, used = qty_scope(index, cleaned.quantity, cleaned.qty_status, pick)
    po = pick.po if pick else None
    line = {
        **base,
        **asdict(cleaned),
        "event_type": reading.event_type,
        "sender_role": reading.sender_role,
        "reason_category": reading.reason_category,
        "affects_delivery": reading.affects_delivery,
        "item": item,
        "item_raw": cleaned.item,
        "item_fix": how,
        "event_scope": "line",
        "a": po.a if po else None,
        "s": po.s if po else None,
        "n": po.n if po else None,
        "r": po.r if po else None,
        "po_supplier": po.supplier if po else None,
        "po_qty": po.qty if po else None,
        "d_order": po.d_order if po else None,
        "d_original": po.d_original if po else None,
        "n_candidates": pick.n_at_level if pick else 0,
        "po_after_email": pick.po_after_email if pick else False,
        "match_level": pick.match_level if pick else index.no_match_reason(item),
        "match_confidence": pick.match_confidence if pick else None,
        "slip_days_vs_original": (
            (cleaned.new_date - po.d_original).days
            if po and po.d_original and cleaned.new_date
            else None
        ),
        "qty_scope": scope,
        "qty_used": used,
        "usable": bool(
            pick and pick.match_confidence in USABLE_CONFIDENCE and cleaned.date_confirmed
        ),
    }
    cands = [
        {
            **base,
            "line_no": cleaned.line_no,
            "rank": c.rank,
            "a": c.po.a,
            "s": c.po.s,
            "n": c.po.n,
            "r": c.po.r,
            "po_supplier": c.po.supplier,
            "po_qty": c.po.qty,
            "d_order": c.po.d_order,
            "d_original": c.po.d_original,
            "match_level": c.match_level,
            "match_confidence": c.match_confidence,
            "n_at_level": c.n_at_level,
            "llm_order_hit": c.llm_order_hit,
            "main_supplier": c.main_supplier,
            "qty_hit": c.qty_hit,
            "po_after_email": c.po_after_email,
            "picked": c.rank == 1,
        }
        for c in found
    ]
    return line, cands


@dataclass(frozen=True)
class _Job:
    cfg: ExtractConfig
    provider: JsonExtractor
    system: str
    prompt_version: str
    index: PackageIndex
    threads: dict[str, list[MailMessage]]
    own: frozenset[str]
    ctx: "_CtxPass | None" = None  # the thread-context pass (`extract.thread_context`)


@dataclass
class _CtxPass:
    """The second reading's provider (Haiku, built by the runner through the cloud guard; None
    when the guard refused), where its readings go (`sink`, key v3ctx / v3pdfctx), where the
    first readings are (`first`) and whether lines could be linked at all (`linked`). After
    `provider_down_after` provider errors in a row the pass stops for the night."""

    provider: JsonExtractor | None
    refused: str | None
    system: str
    sink: "_ReadingsSink | None"
    first: "_ReadingsSink"
    linked: bool
    errors_in_row: int = 0
    stopped: bool = False


def _read(job: _Job, msg: MailMessage, run: Row) -> tuple[Row, list[Row], list[Row]]:
    sent = msg.sent_date
    if sent is None or msg.sent_at is None:
        raise ReadingError("missing_date")
    context = _context(msg.sent_at, job.threads.get(msg.thread_id, []), job.own)
    prompt, truncated, pdf_truncated = user_prompt(
        sent, msg.subject, msg.body, context, _attached(msg.attachments)
    )
    cloud = job.cfg.provider == "haiku"
    prompted = (prompt, truncated, pdf_truncated)
    run_row, lines, cands, _ = _ask(job, job.provider, job.system, msg, run, prompted, cloud)
    return run_row, lines, cands


def _ask(
    job: _Job,
    provider: JsonExtractor,
    system: str,
    msg: MailMessage,
    run: Row,
    prompted: tuple[str, bool, bool],
    cloud: bool,
    *,
    drop_context_dates: bool = False,
) -> tuple[Row, list[Row], list[Row], int]:
    """One `extract_json` call, validated, cleaned and linked: (run row, lines, candidates,
    dates dropped). `drop_context_dates` (the thread-context pass): new dates this email and its
    own PDFs do not support are dropped before the cleaning
    (`thread_context.drop_unsupported_dates`), also counted in `dates_nulled`."""
    sent = msg.sent_date
    if sent is None:
        raise ReadingError("missing_date")
    prompt, truncated, pdf_truncated = prompted
    try:
        raw = provider.extract_json(system, prompt, SCHEMA, job.cfg.timeout_s)
    except Exception as exc:  # any provider failure is recorded, never its message
        stop = getattr(exc, "reason", None)
        if isinstance(stop, str) and _is_model_stop(stop):
            raise ReadingError(f"{MODEL_STOP}:{stop}") from None
        raise ReadingError(f"{PROVIDER_ERROR}:{type(exc).__name__}") from None
    tokens: tuple[int, int] | None = getattr(provider, "last_tokens", None)
    reading = _parse(raw)
    # dates and quantities are confirmed against the email itself (body, then its own PDFs),
    # never against context (thread, forwarded PDFs): an old date cannot pass as a new promise
    text = (msg.subject or "") + "\n" + cut(msg.body)
    pdf_text = own_pdf_text(msg.attachments)
    # `quoted_dates`: a date only in the quoted / forwarded part confirms when the new part and
    # the PDFs do not (clean.py); a block Innova wrote never does
    quoted = quoted_blocks(msg.body, job.own) if job.cfg.linking.quoted_dates else ()
    dropped = 0
    if drop_context_dates:
        reading, dropped = drop_unsupported_dates(reading, sent, text, pdf_text)
    proposed, nulled = clean_date(reading.proposed_date, sent)
    nulled += dropped
    base = {"run_id": run["run_id"], "message_id": msg.key, "sent_date": sent}
    lines: list[Row] = []
    cands: list[Row] = []
    for line_no, model_line in enumerate(reading.lines, 1):
        cleaned, flags = clean_line(line_no, model_line, sent, text, pdf_text, quoted=quoted)
        nulled += flags
        line, found = _line_rows(base, reading, cleaned, job.index, sent)
        lines.append(line)
        cands.extend(found)
    run_row = {
        **run,
        "status": "ok",
        "truncated": truncated,
        "pdf_truncated": pdf_truncated,
        "prompt_chars": len(system) + len(prompt),
        "prompt_tokens": tokens[0] if tokens else None,
        # the window is Ollama's `num_ctx`: it says nothing about a cloud reading
        "ctx_full": None if cloud else (sum(tokens) >= job.cfg.context_window if tokens else None),
        "tokens_in": tokens[0] if tokens else None,
        "tokens_out": tokens[1] if tokens else None,
        "event_type": reading.event_type,
        "sender_role": reading.sender_role,
        "affects_delivery": reading.affects_delivery,
        "reason_category": reading.reason_category,
        "reason_summary": reading.reason_summary,
        "order_numbers": json.dumps(reading.order_numbers),
        "supplier_refs": json.dumps(reading.supplier_refs),
        "proposed_date": proposed,
        "confidence": reading.confidence,
        "n_lines": len(lines),
        "dates_nulled": nulled,
        "n_candidates": len(cands),
        "raw_json": raw,
    }
    return run_row, lines, cands, dropped


def _select(
    messages: list[MailMessage], cfg: ExtractConfig, store: _Store, as_of: date
) -> tuple[list[MailMessage], Counter[str]]:
    done, attempts = store.done_ids(), store.attempts()
    own = frozenset(d.lower() for d in cfg.own_domains)
    skipped: Counter[str] = Counter()
    todo = []
    for msg in messages:
        sent = msg.sent_date
        if msg.key in done:
            skipped["already_done"] += 1
        elif attempts.get(msg.key, 0) >= cfg.max_attempts:
            skipped["max_attempts"] += 1
        elif msg.sender_domain in own:
            skipped["own_domain"] += 1
        elif sent is not None and sent > as_of:
            skipped["after_as_of"] += 1
        elif sent is not None and cfg.since is not None and sent < cfg.since:
            skipped["before_since"] += 1
        else:
            todo.append(msg)
    todo.sort(key=lambda m: (m.sent_at is None, m.sent_at.timestamp() if m.sent_at else 0.0))
    return todo[: cfg.limit] if cfg.limit else todo, skipped


def run_extract(
    cfg: ExtractConfig,
    *,
    store_path: Path,
    package_dir: Path | None,
    as_of: date,
    provider: JsonExtractor,
    stores_root: Path | None = None,
    run_id: str | None = None,
    context_provider: JsonExtractor | None = None,
    context_refused: str | None = None,
) -> ExtractResult:
    """Read every new email of the mailbox; resumable (done message-ids are skipped).

    `stores_root` and `run_id` (the night's) are used with `readings: v2` only.
    `context_provider` reads the emails that need the thread's context (`thread_context`), when
    `extract.thread_context.enabled`; with none, `context_refused` is the guard's reason code
    and those emails are only counted."""
    base = cfg.system_prompt_file.read_text("utf-8") if cfg.system_prompt_file else None
    system = system_prompt(base) if cfg.read_pdfs else (base if base is not None else SYSTEM)
    version = PROMPT_VERSION_PDF if cfg.read_pdfs else PROMPT_VERSION
    own = frozenset(d.lower() for d in cfg.own_domains)
    started = time.monotonic()
    # pass 1: no PDFs
    messages = _unique(iter_messages(cfg.mailbox, sender=cfg.sender, read_pdfs=False))
    log.info("mailbox pass 1 (no PDFs): %.1f s", time.monotonic() - started)
    has_package = package_dir is not None and (package_dir / cs.CONTRACT_DIR).is_dir()
    index = PackageIndex.load(package_dir) if package_dir and has_package else PackageIndex.empty()
    counts: Counter[str] = Counter(messages=len(messages))
    job = _Job(cfg, provider, system, version, index, {}, own)
    if cfg.readings == "v2":
        if stores_root is None:
            raise ExtractError("extract.readings v2 needs stores.root")
        night = run_id or cfg.run_id
        with (
            MailStore(stores_root / "mail.duckdb") as mail,
            ReadingsStore(stores_root / "readings.duckdb") as readings,
        ):
            ids = _email_ids(mail, messages)
            sink = _ReadingsSink(readings, reading_key(cfg), ids, night)
            if cfg.thread_context.enabled:
                ctx_system = ctx_system_prompt(system)
                ctx_sink = None
                if context_provider is not None:
                    key = context_key(cfg, context_provider)
                    ctx_sink = _ReadingsSink(readings, key, ids, night)
                elif context_refused is not None:
                    counts[f"ctx_refused_{context_refused}"] = 1
                ctx = _CtxPass(
                    context_provider, context_refused, ctx_system, ctx_sink, sink, has_package
                )
                job = replace(job, ctx=ctx)
            _extract(job, sink, messages, as_of, counts, mail=mail, night=night, ids=ids)
            counts.update({f"mail_store_{k}": v for k, v in mail.counts().items()})
    else:
        with ExtractionStore(store_path) as store:
            _extract(job, store, messages, as_of, counts)
    counts["package_linked"] = int(has_package)
    log.info("extract done", extra={"counts": dict(counts)})
    return ExtractResult(counts=dict(counts))


def _extract(
    job: _Job,
    store: _Store,
    messages: list[MailMessage],
    as_of: date,
    counts: Counter[str],
    *,
    mail: MailStore | None = None,
    night: str = "",
    ids: dict[str, str] | None = None,
) -> None:
    """Select, read and store tonight's emails (`job.threads` is filled here)."""
    cfg, provider = job.cfg, job.provider
    todo, skipped = _select(messages, cfg, store, as_of)
    counts.update(skipped)
    if cfg.read_pdfs:
        started = time.monotonic()
        messages = _with_pdfs(cfg, messages, todo)  # pass 2: PDFs of todo + their context
        log.info("mailbox pass 2 (PDFs): %.1f s", time.monotonic() - started)
        by_id = {m.key: m for m in messages}
        todo = [by_id[m.key] for m in todo]
        counts.update(f"pdf_{p.status}" for m in todo for p in m.attachments)
        counts.update(f"pdf_{p.origin}" for m in todo for p in m.attachments)
    if mail is not None:
        _add_mail(mail, messages, as_of, night, counts, ids)
    if todo:
        _require_up(provider)
    job = replace(job, threads=_threads(messages))
    attempts = store.attempts()
    down: list[_Failure] = []  # provider failures in a row, not stored yet
    allowance = True  # one group of timeouts may be stored; it comes back after an answer
    for msg in todo:
        failure = _read_and_store(job, store, msg, attempts.get(msg.key, 0) + 1, counts)
        if failure is None:
            _store_failures(store, down, counts)
            down = []
            allowance = True
            continue
        down.append(failure)
        if len(down) >= cfg.provider_down_after:
            _store_timeouts_or_fail(
                provider,
                store,
                down,
                counts,
                allowance,
                f"provider {provider.model} failed on {len(down)} emails in a row "
                f"({counts['read_ok']} read before); those emails stay new for the next run",
            )
            down = []
            allowance = False
    if down and len(down) == len(todo):
        _store_timeouts_or_fail(
            provider,
            store,
            down,
            counts,
            allowance,
            f"provider {provider.model} failed on every email of the run ({len(down)})",
        )
        down = []
    _store_failures(store, down, counts)
    counts.update({f"store_{k}": v for k, v in store.counts().items()})


@dataclass(frozen=True)
class _Failure:
    run: Row
    reason: str
    started: float


PROVIDER_ERROR = "provider_error"
MODEL_STOP = "model_stop"
# The model answered and stopped on this email (the cloud provider's `HaikuError.reason`).
# `stop:` is followed by the API's stop reason, a lowercase code.
_MODEL_STOPS = frozenset({"refusal", "max_tokens"})
_STOP_CODE = re.compile(r"stop:[a-z_]+")
# The server answered the connection and then took too long: `ReadTimeout` (httpx, Ollama),
# `HaikuTimeout` / `APITimeoutError` (cloud), the builtin `TimeoutError`. `ConnectTimeout` and
# `PoolTimeout` are left out on purpose: there the server could not be reached.
TIMEOUT_CLASSES = frozenset({"ReadTimeout", "TimeoutError", "HaikuTimeout", "APITimeoutError"})


def _require_up(provider: JsonExtractor) -> None:
    """Ask the provider first (when it can say): a server that is down or lacks the model fails
    the step before any email is read, so nothing is stored for tonight's emails."""
    status = getattr(provider, "status", None)
    if status is None:
        return
    state = status()
    if not (state.reachable and state.model_available):
        raise ExtractError(
            f"provider {state.model} not available ({state.detail or 'unreachable'}); no email read"
        )


def _is_model_stop(reason: str) -> bool:
    """A provider error's `reason` that is this email's own failure: `refusal`, `max_tokens` or
    `stop:<code>`. An `api:*` reason is not: a request the API rejects (schema, model id, a
    parameter) is rejected for every email, so it stays a provider error and fails the step."""
    return reason in _MODEL_STOPS or _STOP_CODE.fullmatch(reason) is not None


def _is_timeout_reason(reason: str) -> bool:
    """`provider_error:<class>` with the class in `TIMEOUT_CLASSES` (exact names)."""
    prefix, _, name = reason.partition(":")
    return prefix == PROVIDER_ERROR and name in TIMEOUT_CLASSES


def _probed_up(provider: JsonExtractor) -> bool:
    """The provider's `status()` says it is up now and that it really asked the server. No
    `status`, or one that makes no call (`probed` false, the cloud provider), is not proof."""
    status = getattr(provider, "status", None)
    if status is None:
        return False
    state = status()
    return bool(state.probed and state.reachable and state.model_available)


def _store_timeouts_or_fail(
    provider: JsonExtractor,
    store: _Store,
    down: list[_Failure],
    counts: Counter[str],
    allowance: bool,
    message: str,
) -> None:
    """The held failures look like a provider that is down: raise `ExtractError(message)` with
    nothing stored, unless they are all timeouts, the allowance is not used and the provider is
    proven alive (a reading in this run, or a probed status). Then they are the emails' own
    failures: stored, an attempt counted, so an email that always times out stops after
    `max_attempts` nights instead of failing every night."""
    timeouts = all(_is_timeout_reason(f.reason) for f in down)
    if not (timeouts and allowance and (counts["read_ok"] > 0 or _probed_up(provider))):
        raise ExtractError(message)
    log.warning("provider %s alive: %d timeouts stored as failed", provider.model, len(down))
    _store_failures(store, down, counts)


def _store_failures(store: _Store, failures: list[_Failure], counts: Counter[str]) -> None:
    for f in failures:
        _fail(store, f.run, f.reason, f.started, counts)


def _read_and_store(
    job: _Job, store: _Store, msg: MailMessage, attempt: int, counts: Counter[str]
) -> _Failure | None:
    """Read and store one email. A provider error is returned, not stored: the caller decides
    whether the provider is down (nothing stored) or this email failed (stored as today)."""
    run: dict[str, Any] = {
        "run_id": job.cfg.run_id,
        "message_id": msg.key,
        "attempt": attempt,
        "model": job.provider.model,
        "prompt_version": job.prompt_version,
        "sent_date": msg.sent_date,
        "thread_id": msg.thread_id,
    }
    started = time.monotonic()
    try:
        run_row, lines, cands = _read(job, msg, run)
        run_row["seconds"] = time.monotonic() - started
        store.insert_reading(run_row, lines, cands)
    except ReadingError as exc:
        if exc.reason.startswith(PROVIDER_ERROR + ":"):
            return _Failure(run, exc.reason, started)
        _fail(store, run, exc.reason, started, counts)
        return None
    except Exception as exc:  # e.g. a store error: recorded, retried on the next run
        _fail(store, run, f"error:{type(exc).__name__}", started, counts)
        return None
    counts["read_ok"] += 1
    counts["lines"] += len(lines)
    counts["candidates"] += len(cands)
    counts["usable_events"] += sum(1 for line in lines if line["usable"])
    if job.ctx is not None:
        try:
            _second_pass(job, job.ctx, msg, run_row, lines, counts)
        except Exception as exc:  # the first reading is stored: a second-pass error stays its own
            log.warning("thread-context reading failed", extra={"error": type(exc).__name__})
            counts["ctx_failed"] += 1
            counts["ctx_failed_error"] += 1
    return None


def _fail(store: _Store, run: Row, reason: str, started: float, counts: Counter[str]) -> None:
    store.insert_failure(
        {**run, "status": "failed", "error": reason, "seconds": time.monotonic() - started}
    )
    counts["failed"] += 1
    counts[f"failed_{reason.split(':', 1)[0]}"] += 1


def _first_message(thread: list[MailMessage], msg: MailMessage) -> MailMessage | None:
    """The thread's first message, when it is earlier than `msg`."""
    dated = [m for m in thread if m.sent_at is not None and m.key != msg.key]
    first = min(dated, key=lambda m: m.sent_at or datetime.max, default=None)
    if first is None or msg.sent_at is None or first.sent_at is None:
        return None
    return first if first.sent_at < msg.sent_at else None


def _earlier_readings(ctx: _CtxPass, thread: list[MailMessage], msg: MailMessage) -> list[Any]:
    """The stored first-pass readings of every earlier message of the thread, most recent
    first (the prompt keeps `thread_context.MAX_EARLIER`)."""
    sent = msg.sent_at
    if sent is None:
        return []
    earlier = [m for m in thread if m.sent_at is not None and m.sent_at < sent]
    earlier.sort(key=lambda m: m.sent_at or sent, reverse=True)
    found = (ctx.first.earlier(m.key) for m in earlier)
    return [r for r in found if r is not None]


def _second_pass(
    job: _Job, ctx: _CtxPass, msg: MailMessage, first: Row, lines: list[Row], counts: Counter[str]
) -> None:
    """Read `msg` again with the thread's context when its first reading needs it. Its result
    is stored under the context key; the first reading is never changed. Any failure here is
    the second reading's (stored with a reason code), never the email's."""
    reason = second_pass_reason(first.get("affects_delivery"), lines, ctx.linked)
    if reason is None:
        return
    counts["ctx_needed"] += 1
    counts[f"ctx_needed_{reason}"] += 1
    if ctx.provider is None or ctx.sink is None:
        counts["ctx_skipped_refused"] += 1
        return
    if ctx.stopped:
        counts["ctx_skipped_provider_down"] += 1
        return
    sent = msg.sent_date
    if sent is None:
        return
    thread = job.threads.get(msg.thread_id, [])
    first_msg = _first_message(thread, msg)
    head = (
        (first_msg.sent_date or sent, first_msg.sender_domain in job.own, first_msg.body)
        if first_msg is not None and first_msg.sent_date is not None
        else None
    )
    earlier = _earlier_readings(ctx, thread, msg)
    own_pdfs = tuple(p for p in msg.attachments if p.origin == "own")  # earlier PDFs not re-sent
    prompted = ctx_user_prompt(sent, msg.subject, msg.body, head, earlier, _attached(own_pdfs))
    run: dict[str, Any] = {
        "run_id": job.cfg.run_id,
        "message_id": msg.key,
        "attempt": ctx.sink.attempts().get(msg.key, 0) + 1,
        "model": ctx.provider.model,
        "prompt_version": ctx_prompt_version(job.cfg.read_pdfs),
        "sent_date": sent,
        "thread_id": msg.thread_id,
    }
    # the minimum-data rule: the log keeps sizes and a hash, never the prompt
    log.info(
        "thread-context reading",
        extra={
            "reason": reason,
            "prompt_chars": len(prompted[0]),
            "prompt_sha256": hashlib.sha256(prompted[0].encode()).hexdigest()[:16],
            "earlier_readings": len(earlier),
            "first_message": head is not None,
        },
    )
    started = time.monotonic()
    try:
        row, ctx_lines, cands, dropped = _ask(
            job, ctx.provider, ctx.system, msg, run, prompted, True, drop_context_dates=True
        )
        row["seconds"] = time.monotonic() - started
        ctx.sink.insert_reading(row, ctx_lines, cands)
    except ReadingError as exc:
        if exc.reason.startswith(PROVIDER_ERROR + ":"):
            ctx.errors_in_row += 1
            if ctx.errors_in_row >= job.cfg.provider_down_after:
                ctx.stopped = True
                counts["ctx_stopped_provider_down"] = 1
        _ctx_fail(ctx, run, exc.reason, started, counts)
        return
    except Exception as exc:  # e.g. a store error: recorded, the first reading stands
        _ctx_fail(ctx, run, f"error:{type(exc).__name__}", started, counts)
        return
    ctx.errors_in_row = 0
    counts["ctx_read_ok"] += 1
    counts["ctx_dates_dropped"] += dropped
    usable_before = sum(1 for ln in lines if ln["usable"])
    usable_after = sum(1 for ln in ctx_lines if ln["usable"])
    counts["ctx_usable_lines"] += usable_after
    if usable_before == 0 and usable_after > 0:
        counts["ctx_newly_linked"] += 1


def _ctx_fail(ctx: _CtxPass, run: Row, reason: str, started: float, counts: Counter[str]) -> None:
    if ctx.sink is not None:
        ctx.sink.insert_failure(
            {**run, "status": "failed", "error": reason, "seconds": time.monotonic() - started}
        )
    counts["ctx_failed"] += 1
    counts[f"ctx_failed_{reason.split(':', 1)[0]}"] += 1
