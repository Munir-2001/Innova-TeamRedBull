# App (steps 1, 2): the `innova-agent readings-import` command: silver's saved v3 readings and
#   the mailbox parse, imported once into our mail and readings stores, no LLM.
# Input -> output: readings DuckDB + emails parquet + nightly YAML (sender section) + a reading
#   key -> mail.duckdb `messages` / `message_ids` / `message_text`, readings.duckdb
#   `reading_runs` / `reading_lines` / `import_batches`; counts on stdout.
# Called by: innova_agent/cli.py.
"""Readings import (plan T13, #49): the app's own events without a 135-hour LLM run.

Reads what `link-replay` reads, through its own loaders (`load_readings`, `read_email_rows`),
and writes it into our stores instead of comparing it:

- every email of the parse goes into the mail store, dated or not, in file order, with
  `email_id` = the export's `i` (kept in `message_ids` as source `silver-export`), the sender
  key from the config's `extract.sender` and the sender domain, the thread, the parent's
  Message-ID and the send time (the store keeps the Rome date). `from_` is read only to derive
  the sender key and domain; `to` and `cc` are never read, and no address reaches a store;
- every valid reading of the run (`error IS NULL`, the latest when read twice) goes into the
  readings store under the given key with `message_id` = that `email_id`, its lines in stored
  `line_no` order, cleaned as the builder cleans them; a reading whose email is missing or
  undated, or which the key already holds, is skipped and counted;
- one `import_batches` row (file name, sha256 and run of the source) is written last, so an
  interrupted import can be run again; its id holds the reading key, so once it is written the
  same file, run and key are refused, and a retry under a corrected key is not.

Before any store is opened for writing, one read pass over the mail store (`preflight`) refuses
the import when an export id already belongs to another message (in the store, or twice in the
file), or when a nightly run already stored one of these messages: the import comes first.

`--dry-run` opens the stores read-only (when they exist), runs the same pass, prints its two
counts and writes nothing; it is refused like the real run. Output: counts
only, never an id, code, date or text. Inputs are opened read-only; DuckDB messages, which can
quote data values, are reduced to their class name.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.nightly.link_replay import (
    Readings,
    ReplayError,
    _msg_id,
    _sent_at,
    load_readings,
    load_replay_config,
    read_email_rows,
    thread_of,
)
from steps.s01_email_in.mail_store import (
    MailStore,
    normal_message_id,
    rome_date,
    thread_key,
    utc_naive,
)
from steps.s01_email_in.mailbox import MailMessage
from steps.s01_email_in.sender import sender_domain, sender_key
from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.llm_v3 import V3Reading, cut
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.shared.nightly.config import SenderConfig
from steps.shared.stores.core import MigrationError

SOURCE = "silver-export"
Row = dict[str, Any]


Identity = tuple[str, datetime | None]  # normalised Message-ID, send time (UTC, naive)


class ImportRefused(ReplayError):
    """The import would repeat a batch or write where it must not. `counts` is set by a dry
    run, which still reports what it found."""

    def __init__(self, message: str, counts: Counter[str] | None = None) -> None:
        super().__init__(message)
        self.counts = counts


@dataclass(frozen=True)
class ImportedReading:
    email_id: str
    run: Row
    lines: list[Row]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def batch_id_of(sha256: str, source_run: str, key: ReadingKey) -> str:
    """The batch of one source file and run under one reading key: a retry under a corrected
    key is another batch."""
    key_hash = hashlib.sha256("|".join(key.params()).encode("utf-8")).hexdigest()
    return f"{source_run}:{sha256[:16]}:{key_hash[:8]}"


def message_of(row: Row, sender_cfg: SenderConfig) -> MailMessage:
    """One parse row as the mail store takes it; no PDF text (the parse has none)."""
    sender = row["from_"]
    return MailMessage(
        message_id=_msg_id(row["message_id"]),
        thread_id=thread_of(row),
        sent_at=_sent_at(row["date"]),
        sender_domain=sender_domain(sender),
        subject=str(row["subject"] or ""),
        body=str(row["body"] or ""),
        sender_key=sender_key(sender, sender_cfg),
        in_reply_to=_msg_id(row["in_reply_to"]),
    )


def reading_rows(
    email_id: str,
    msg: MailMessage,
    reading: V3Reading,
    line_nos: list[int],
    *,
    key: ReadingKey,
    source_run: str,
    batch_id: str,
    attempt: int,
) -> ImportedReading:
    """The run row and line rows of one reading; lines cleaned against the email's text as the
    builder cleans them (subject + new part of the body; the parse has no PDF text)."""
    assert msg.sent_at is not None  # noqa: S101 - undated mail is skipped by the caller
    sent: date = rome_date(msg.sent_at)
    ids = {
        "run_id": source_run,
        "message_id": email_id,
        **asdict(key),
        "attempt": attempt,
    }
    shared = {
        "sent_date": sent,
        "event_type": reading.event_type,
        "sender_role": reading.sender_role,
        "reason_category": reading.reason_category,
        "affects_delivery": reading.affects_delivery,
    }
    text = msg.subject + "\n" + cut(msg.body)
    lines: list[Row] = []
    nulled = 0
    for line_no, model_line in zip(line_nos, reading.lines, strict=True):
        cleaned, flags = clean_line(line_no, model_line, sent, text)
        nulled += flags
        lines.append({**ids, **shared, **asdict(cleaned)})
    run = {
        **ids,
        **shared,
        "status": "ok",
        "error": None,
        "batch_id": batch_id,
        "thread_id": thread_key(msg.thread_id),
        "reason_summary": reading.reason_summary,  # copied as stored, never printed
        "order_numbers": json.dumps(reading.order_numbers),
        "supplier_refs": json.dumps(reading.supplier_refs),
        "proposed_date": reading.proposed_date,
        "confidence": reading.confidence,
        "n_lines": len(lines),
        "dates_nulled": nulled,
    }
    return ImportedReading(email_id, run, lines)


@dataclass(frozen=True)
class Preflight:
    """What the mail store already holds against the parse: counts only."""

    conflicting_ids: int  # export ids that name two different messages
    stored_by_nightly: int  # rows not imported yet whose message a nightly run stored
    skipped: int  # rows the mail store will not take: id already stored, or repeated in the file

    def refusal(self) -> str | None:
        parts: list[str] = []
        if self.conflicting_ids:
            parts.append(f"{self.conflicting_ids} export ids already belong to other messages")
        if self.stored_by_nightly:
            parts.append(
                f"the mail store already holds {self.stored_by_nightly} of these messages "
                "from a nightly run; the import must come first"
            )
        return "; ".join(parts) or None


def _identity(msg: MailMessage) -> Identity:
    return normal_message_id(msg.message_id), utc_naive(msg.sent_at) if msg.sent_at else None


def _same_message(a: Identity, b: Identity) -> bool:
    """By Message-ID when either has one; two messages without one are told apart by their
    send time (both undated count as the same)."""
    if a[0] or b[0]:
        return a[0] == b[0]
    return a[1] == b[1]


def preflight(mail_store: Path, ordered: list[tuple[str, MailMessage]]) -> Preflight:
    """Compare the parse with the mail store, read-only; a missing store holds nothing."""
    stored: dict[str, Identity] = {}
    mapped: dict[str, str] = {}
    nightly: set[str] = set()
    if mail_store.is_file():
        with MailStore.read_only(mail_store) as mail:
            message_ids = mail.message_ids_by_email_id()
            sent = mail.sent_at_by_email_id()
            mapped = mail.source_ids(SOURCE)
        stored = {email_id: (mid, sent[email_id]) for email_id, mid in message_ids.items()}
        imported = set(mapped.values())
        nightly = {mid for email_id, mid in message_ids.items() if mid and email_id not in imported}

    first: dict[str, Identity] = {}
    conflicts: set[str] = set()
    skipped = by_nightly = 0
    for email_id, msg in ordered:
        mine = _identity(msg)
        held = stored.get(mapped.get(email_id, email_id))
        repeated = email_id in first
        earlier = first.setdefault(email_id, mine)
        if not _same_message(earlier, mine) or (held is not None and not _same_message(held, mine)):
            conflicts.add(email_id)
        skipped += repeated or held is not None
        # an id already mapped was imported before the night: a retry under another key passes
        by_nightly += email_id not in mapped and mine[0] in nightly
    return Preflight(len(conflicts), by_nightly, skipped)


def _check_paths(inputs: list[Path], stores: list[Path]) -> None:
    from innova_agent.machine import repo_root

    repo = repo_root()
    resolved_inputs = {p.resolve() for p in inputs}
    for store in stores:
        target = store.resolve()
        if target in resolved_inputs:
            raise ImportRefused(f"a store path is an input file: {store}")
        if repo is not None and target.is_relative_to(repo.resolve()):
            raise ImportRefused(f"stores hold real data and must be outside the repo: {store}")
    if len({s.resolve() for s in stores}) != len(stores):
        raise ImportRefused("--mail-store and --readings-store must be different files")


def _open_readings(path: Path, dry_run: bool) -> ReadingsStore | None:
    """The readings store to write; for a dry run read-only, None when it does not exist yet."""
    if not dry_run:
        return ReadingsStore(path)
    return ReadingsStore.read_only(path) if path.is_file() else None


def run_import(
    *,
    readings_path: Path,
    run_id: str,
    emails_path: Path,
    config_path: Path,
    mail_store: Path,
    readings_store: Path,
    key: ReadingKey,
    dry_run: bool = False,
) -> Counter[str]:
    """Import the run's readings and the parse's emails; return the counts. The caller checks
    the machine lock first."""
    if not all(key.params()) or not run_id.strip():
        raise ReplayError("provider, model, prompt version and run id must not be empty")
    _check_paths([readings_path, emails_path, config_path], [mail_store, readings_store])
    cfg = load_replay_config(config_path)
    readings = load_readings(readings_path, run_id)
    rows = read_email_rows(emails_path)
    sha256 = file_sha256(readings_path)
    ordered = [(str(row["i"]).strip(), message_of(row, cfg.sender)) for row in rows]
    pre = preflight(mail_store, ordered)
    refusal = pre.refusal()
    if refusal and not dry_run:  # a dry run reports its counts first (_import)
        raise ImportRefused(refusal)
    store = _open_readings(readings_store, dry_run)
    try:
        return _import(
            store,
            mail_store,
            readings,
            ordered,
            pre,
            key=key,
            source=(readings_path.name, sha256, run_id),
            dry_run=dry_run,
        )
    finally:
        if store is not None:
            store.close()


def _import(
    store: ReadingsStore | None,
    mail_store: Path,
    readings: Readings,
    ordered: list[tuple[str, MailMessage]],
    pre: Preflight,
    *,
    key: ReadingKey,
    source: tuple[str, str, str],
    dry_run: bool,
) -> Counter[str]:
    source_file, sha256, run_id = source
    batch_id = batch_id_of(sha256, run_id, key)
    if store is not None and store.has_import_batch(batch_id):
        raise ImportRefused("this readings file and run were already imported under this key")
    counts: Counter[str] = Counter()
    counts["errors"] = readings.counts["readings_error_runs"] + readings.counts["readings_invalid"]

    messages: dict[str, MailMessage] = {}
    for email_id, msg in ordered:
        messages.setdefault(email_id, msg)
        counts["emails_without_date"] += msg.sent_at is None

    done = store.done_ids(key) if store is not None else set()
    attempts = store.attempts(key) if store is not None else {}

    planned: list[ImportedReading] = []
    for email_id, reading in readings.by_email.items():
        found = messages.get(email_id)
        if found is None or found.sent_at is None:
            counts["readings_skipped_no_dated_email"] += 1
            continue
        if email_id in done:
            counts["readings_skipped_already_read"] += 1
            continue
        planned.append(
            reading_rows(
                email_id,
                found,
                reading,
                readings.line_nos[email_id],
                key=key,
                source_run=run_id,
                batch_id=batch_id,
                attempt=attempts.get(email_id, 0) + 1,
            )
        )
    counts["readings_skipped"] = (
        counts["readings_skipped_no_dated_email"] + counts["readings_skipped_already_read"]
    )

    if dry_run:
        counts["emails"] = len(ordered) - pre.skipped
        counts["emails_skipped"] = pre.skipped
        counts["emails_conflicting_id"] = pre.conflicting_ids
        counts["emails_already_stored_by_nightly"] = pre.stored_by_nightly
        counts["readings"] = len(planned)
        counts["lines"] = sum(len(p.lines) for p in planned)
        refusal = pre.refusal()
        if refusal:
            raise ImportRefused(refusal, counts)
        return counts
    assert store is not None  # noqa: S101 - opened read-write when not a dry run

    with MailStore(mail_store) as mail:
        for email_id, msg in ordered:
            added = mail.add(msg, batch_id, email_id=email_id, source=SOURCE, source_id=email_id)
            counts["emails" if added is not None else "emails_skipped"] += 1
    for item in planned:
        store.insert_reading(item.run, item.lines)
        counts["readings"] += 1
        counts["lines"] += len(item.lines)
    store.insert_import_batch(
        {
            "batch_id": batch_id,
            "source_file": source_file,
            "sha256": sha256,
            "source_run": run_id,
            "n_rows": counts["readings"],
        }
    )
    return counts


# ---- CLI -----------------------------------------------------------------------------------------
SHOWN = (
    "emails",
    "emails_skipped",
    "emails_without_date",
    "readings",
    "lines",
    "readings_skipped",
    "readings_skipped_no_dated_email",
    "readings_skipped_already_read",
    "errors",
)
DRY_RUN_SHOWN = (*SHOWN, "emails_conflicting_id", "emails_already_stored_by_nightly")


def _counts_line(counts: Counter[str], dry_run: bool) -> str:
    head = "dry run, nothing written" if dry_run else "imported"
    shown = DRY_RUN_SHOWN if dry_run else SHOWN
    return f"{head}: " + ", ".join(f"{k} {int(counts[k])}" for k in shown)


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "readings-import",
        help="import silver's saved v3 readings and the mailbox parse into the mail and "
        "readings stores, once (no LLM, counts only)",
    )
    p.add_argument("--readings", required=True, help="DuckDB with llm_v3_runs / llm_v3_lines")
    p.add_argument("--run-id", required=True, help="run id of the readings to import")
    p.add_argument("--emails", required=True, help="emails parquet (mailbox parse, column i)")
    p.add_argument("--config", required=True, help="nightly YAML (extract.sender)")
    p.add_argument("--mail-store", required=True, help="mail.duckdb (created if absent)")
    p.add_argument("--readings-store", required=True, help="readings.duckdb (created if absent)")
    p.add_argument("--provider", required=True, help="reading key: provider")
    p.add_argument("--model", required=True, help="reading key: model")
    p.add_argument("--prompt-version", required=True, help="reading key: prompt version")
    p.add_argument("--dry-run", action="store_true", help="print the counts, write nothing")
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    from innova_agent.machine import ensure_allowed

    readings_path = Path(args.readings).expanduser()
    emails_path = Path(args.emails).expanduser()
    # the inputs carry no synthetic marker: they count as real data
    ensure_allowed(None, readings_path, "readings file")  # MachineLockError: cli.main, exit 2
    ensure_allowed(None, emails_path, "emails file")
    try:
        counts = run_import(
            readings_path=readings_path,
            run_id=args.run_id,
            emails_path=emails_path,
            config_path=Path(args.config).expanduser(),
            mail_store=Path(args.mail_store).expanduser(),
            readings_store=Path(args.readings_store).expanduser(),
            key=ReadingKey(args.provider, args.model, args.prompt_version),
            dry_run=args.dry_run,
        )
    except ImportRefused as exc:
        if exc.counts is not None:
            print(_counts_line(exc.counts, dry_run=True))
        print(f"readings import refused: {exc}", file=sys.stderr)
        return 1
    except ReplayError as exc:
        print(f"readings import failed: {exc}", file=sys.stderr)
        return 1
    except MigrationError as exc:  # names the store file only
        print(f"readings import failed: {exc}", file=sys.stderr)
        return 1
    except (duckdb.Error, ValueError) as exc:
        # DuckDB and validation messages can quote data values: the class name only
        print(f"readings import failed: {type(exc).__name__} (details withheld)", file=sys.stderr)
        return 1
    print(_counts_line(counts, args.dry_run))
    return 0
