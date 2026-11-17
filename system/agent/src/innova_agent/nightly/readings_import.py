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
  interrupted import can be run again; once it is written, the same file and run are refused.

`--dry-run` opens the stores read-only (when they exist) and writes nothing. Output: counts
only, never an id, code, date or text. Inputs are opened read-only; DuckDB messages, which can
quote data values, are reduced to their class name.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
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
from steps.s01_email_in.mail_store import MailStore, rome_date, thread_key
from steps.s01_email_in.mailbox import MailMessage
from steps.s01_email_in.sender import sender_domain, sender_key
from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.llm_v3 import V3Reading, cut
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.shared.nightly.config import SenderConfig
from steps.shared.stores.core import MigrationError

SOURCE = "silver-export"
Row = dict[str, Any]


class ImportRefused(ReplayError):
    """The import would repeat a batch or write where it must not."""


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


def batch_id_of(sha256: str, source_run: str) -> str:
    return f"{source_run}:{sha256[:16]}"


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
    store = _open_readings(readings_store, dry_run)
    try:
        return _import(
            store,
            mail_store,
            readings,
            rows,
            cfg.sender,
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
    rows: list[Row],
    sender_cfg: SenderConfig,
    *,
    key: ReadingKey,
    source: tuple[str, str, str],
    dry_run: bool,
) -> Counter[str]:
    source_file, sha256, run_id = source
    if store is not None and store.has_import_batch(sha256, run_id):
        raise ImportRefused("this readings file and run were already imported")
    batch_id = batch_id_of(sha256, run_id)
    counts: Counter[str] = Counter()
    counts["errors"] = readings.counts["readings_error_runs"] + readings.counts["readings_invalid"]

    messages: dict[str, MailMessage] = {}
    ordered: list[tuple[str, MailMessage]] = []
    for row in rows:
        email_id = str(row["i"]).strip()
        msg = message_of(row, sender_cfg)
        ordered.append((email_id, msg))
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
        counts["emails"] = len(ordered)
        counts["readings"] = len(planned)
        counts["lines"] = sum(len(p.lines) for p in planned)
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
    head = "dry run, nothing written" if args.dry_run else "imported"
    print(f"{head}: " + ", ".join(f"{k} {int(counts[k])}" for k in SHOWN))
    return 0
