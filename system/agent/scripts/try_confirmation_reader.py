"""Manual check of the confirmation reader on one email's PDFs. Never run by the tests or by make.

    cd system/agent
    uv run python scripts/try_confirmation_reader.py --email-date 2025-11-20 \\
        [--repeat 3] [--out /path/outside/the/repo/reading.json] first.pdf [second.pdf ...]

Sends the selected PDFs to the cloud provider (Claude Haiku) as the Intake agent, so everything
the app asks is asked here too, in this order: the machine lock on each PDF (`MACHINE`,
`REAL_DATA_ROOT`), the database (one `agent_run` audit row per reading: no audit, no call), then
the cloud guard (`CLOUD_LLM_CONSENT`, `CLOUD_LLM_AGENTS` with `intake`, `ANTHROPIC_API_KEY`, all
from the settings / `.env`). A refusal is one line on stderr and exit code 2.

stdout holds counts only: status, documents, lines, per field how many are present / missing,
tokens. The reading itself (the first one with --repeat) goes only to `--out PATH`, which must
lie outside the repo. With --repeat N (at most 5) the same PDFs are read N times and stderr
says, per field, whether the value was the same in every reading: field names and line numbers
only, never the values. Stderr also says, per reading and per document, its type, whether it
is usable (and why not), the lines check, the NUMBER of Innova codes missing and of values not
written in the PDF (never the codes or the values), and whether the reading was retried.

With `--check --erp-parquet FOLDER` (and `--out`), the first reading is then compared with its
purchase order (`steps/s03_po_line/confirmation_bridge.check_reading`, the ERP Parquet source,
`movord_clean.parquet` + `testord_clean.parquet` in FOLDER, under the same machine lock as the
PDFs). stdout: per document its status, reason, verdict, severity and the KINDS of the
differences, no values. stderr: counts, and which discount reading (percent / fraction)
rebuilds the ERP line value. The full result, with the order found and each difference (kind,
PO line, PO value, confirmed value, days late), goes to `<--out without .json>.check.json`,
outside the repo like `--out`. `--ship-days` defaults to the CONFIRMATION_SHIP_DAYS setting (0);
`--sender-account` (repeatable) keeps only that supplier's orders.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from innova_agent import db, machine
from innova_agent.agents import factory
from innova_agent.agents.base import AGENT_ACTOR, AgentAudit, DbAgentAudit
from innova_agent.agents.intake import CONFIRMATION_ENTITY, IntakeAgent, IntakeInput
from innova_agent.config import get_settings
from innova_agent.models import AuditLog
from steps.confirmations.read import (
    MAX_PDFS,
    ConfirmationDocument,
    ConfirmationLine,
    ConfirmationReading,
    select_pdfs,
)
from steps.s01_email_in.attachments import read_pdf
from steps.s03_po_line.confirmation_bridge import (
    MOVORD,
    TESTORD,
    DocumentCheck,
    ErpParquetPoSource,
    PoSource,
    check_reading,
    discount_scale_counts,
)
from steps.shared.llm.provider import PdfJsonExtractor

MAX_REPEAT = 5

DOCUMENT_CHECKS: dict[str, Callable[[ConfirmationDocument], Any]] = {
    "order_ref": lambda d: (
        (d.order_ref.number, d.order_ref.series, d.order_ref.year) if d.order_ref else None
    ),
    "order_ref_source": lambda d: d.order_ref_source,
    "supplier_doc_number": lambda d: d.supplier_doc_number,
}
LINE_CHECKS: dict[str, Callable[[ConfirmationLine], Any]] = {
    "innova_item": lambda line: line.innova_item,
    "supplier_item": lambda line: line.supplier_item,
    "quantity": lambda line: line.quantity.value,
    "unit_price": lambda line: line.unit_price.value,
    "date": lambda line: line.date.value,
    "date_kind": lambda line: line.date_kind,
}
# The fields counted present / missing on stdout (None = missing).
DOCUMENT_COUNTS: dict[str, Callable[[ConfirmationDocument], Any]] = {
    "order_ref": lambda d: d.order_ref,
    "supplier_doc_number": lambda d: d.supplier_doc_number,
    "doc_date": lambda d: d.doc_date.value,
    "currency": lambda d: d.currency_text,
}
LINE_COUNTS: dict[str, Callable[[ConfirmationLine], Any]] = {
    "innova_item": lambda line: line.innova_item,
    "supplier_item": lambda line: line.supplier_item,
    "quantity": lambda line: line.quantity.value,
    "unit": lambda line: line.unit,
    "unit_price": lambda line: line.unit_price.value,
    "discount": lambda line: line.discount.value,
    "line_amount": lambda line: line.line_amount.value,
    "date": lambda line: line.date.value,
    "requested_date": lambda line: line.requested_date.value,
    "evidence": lambda line: line.evidence,
}


def _repeat(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_REPEAT:
        raise argparse.ArgumentTypeError(f"--repeat must be between 1 and {MAX_REPEAT}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read one email's confirmation PDFs.")
    parser.add_argument("pdfs", nargs="+", type=Path)
    parser.add_argument("--email-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--model", default=None, help="default: HAIKU_MODEL of the settings")
    parser.add_argument("--out", type=Path, default=None, help="reading as JSON; outside the repo")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-pdfs", type=int, default=MAX_PDFS)
    parser.add_argument("--repeat", type=_repeat, default=1, help=f"read N times (1-{MAX_REPEAT})")
    parser.add_argument("--check", action="store_true", help="compare with the PO (needs --out)")
    parser.add_argument("--erp-parquet", type=Path, default=None, help="folder of the ERP tables")
    parser.add_argument(
        "--ship-days", type=int, default=None, help="default: CONFIRMATION_SHIP_DAYS"
    )
    parser.add_argument("--sender-account", action="append", default=[], help="repeatable")
    return parser.parse_args(argv)


def check_path(out: Path) -> Path:
    """Where `--check` writes its result: next to `--out`."""
    return out.with_name(out.stem + ".check.json")


def _check_json(check: DocumentCheck) -> dict[str, Any]:
    result = check.result
    return {
        "document": check.index + 1,
        "status": check.status,
        "reason": check.reason,
        "po_found": list(check.po_key) if check.po_key else None,
        "po_number": check.po_number,
        "verdict": result.verdict if result else None,
        "severity": result.severity if result else None,
        "differences": [
            {
                "kind": m.kind,
                "severity": m.severity,
                "po_lines": list(m.po_line_no),
                "po_value": m.po_value,
                "confirmed_value": m.confirmed_value,
                "days_late": m.days_late,
                "title": m.title,
            }
            for m in (result.mismatches if result else ())
        ],
        "bridge_notes": list(check.notes),
        "notes": list(result.notes) if result else [],
    }


def check_rows(checks: Sequence[DocumentCheck]) -> list[str]:
    """stdout of --check: enums and counts per document, never a value."""
    out = []
    for c in checks:
        r = c.result
        kinds = Counter(m.kind for m in (r.mismatches if r else ()))
        listed = ",".join(f"{k}x{n}" for k, n in sorted(kinds.items())) or "-"
        out.append(
            f"check doc {c.index + 1}: status={c.status} reason={c.reason or '-'} "
            f"po_found={'yes' if c.po_key else 'no'} verdict={r.verdict if r else '-'} "
            f"severity={(r.severity if r else None) or '-'} differences={listed}"
        )
    return out


def check_counts(checks: Sequence[DocumentCheck], source: PoSource) -> list[str]:
    """stderr of --check: counts only."""
    status = Counter(c.status for c in checks)
    verdicts = Counter(c.result.verdict for c in checks if c.result)
    out = [
        "check: "
        + " ".join(f"{k}={status.get(k, 0)}" for k in ("checked", "to_check", "not_confirmation")),
        "check verdicts: "
        + " ".join(
            f"{k}={verdicts.get(k, 0)}" for k in ("matched", "mismatch", "to_check", "not_checked")
        ),
    ]
    if isinstance(source, ErpParquetPoSource):
        scale = discount_scale_counts(source.lines)
        out.append("erp discount reading: " + " ".join(f"{k}={v}" for k, v in scale.items()))
    return out


def _same(values: Sequence[Any]) -> str:
    return "same" if all(v == values[0] for v in values) else "DIFFERENT"


def stability(readings: Sequence[ConfirmationReading]) -> list[str]:
    """Per field: same in every reading or not. Names and positions only, never the values.
    Documents and lines are compared by position, up to the count every reading has."""
    out = [f"stability over {len(readings)} readings:"]
    out.append(f"status: {_same([r.status for r in readings])}")
    docs = [r.documents for r in readings]
    out.append(f"documents count: {_same([len(d) for d in docs])}")
    for i in range(min(len(d) for d in docs)):
        doc = [d[i] for d in docs]
        for name, get in DOCUMENT_CHECKS.items():
            out.append(f"doc {i + 1} {name}: {_same([get(d) for d in doc])}")
        lines = [d.lines for d in doc]
        counts = [len(ls) for ls in lines]
        out.append(f"doc {i + 1} lines count: {_same(counts)}")
        for j in range(min(counts)):
            for name, get_line in LINE_CHECKS.items():
                values = [get_line(ls[j]) for ls in lines]
                out.append(f"doc {i + 1} line {j + 1} {name}: {_same(values)}")
        out += [
            f"doc {i + 1} line {j + 1}: not in every reading"
            for j in range(min(counts), max(counts))
        ]
    counts = [len(d) for d in docs]
    out += [f"doc {i + 1}: not in every reading" for i in range(min(counts), max(counts))]
    return out


def summary(reading: ConfirmationReading) -> list[str]:
    """What stdout shows of a reading: status and counts, never a value."""
    documents = reading.documents
    lines = [line for doc in documents for line in doc.lines]
    out = [f"status: {reading.status}"]
    if reading.error_type:  # a class name and, for the cloud provider, its reason
        out.append(f"error_type: {reading.error_type}")
    out += [f"documents: {len(documents)}", f"lines: {len(lines)}"]
    for name, get in DOCUMENT_COUNTS.items():
        present = sum(get(doc) is not None for doc in documents)
        out.append(f"doc {name}: present={present} missing={len(documents) - present}")
    for name, get_line in LINE_COUNTS.items():
        present = sum(get_line(line) is not None for line in lines)
        out.append(f"line {name}: present={present} missing={len(lines) - present}")
    return out


def checks(reading: ConfirmationReading, n: int = 1) -> list[str]:
    """Per document: type, usable and reason, lines check, how many codes are missing and how
    many values the PDF does not show. Enum values and counts only, never a value read from
    the document."""
    out = [
        f"reading {n}: status={reading.status} error={reading.error_type or '-'} "
        f"lines_check={reading.lines_check} missing_codes={len(reading.missing_codes)} "
        f"retried_too_long={reading.retried_too_long} retried={reading.retried} "
        f"retry_kept={reading.retry_kept}"
    ]
    for i, doc in enumerate(reading.documents, 1):
        out.append(
            f"reading {n} doc {i}: doc_type={doc.doc_type} usable={doc.usable} "
            f"reason={doc.unusable_reason or '-'} lines={len(doc.lines)} "
            f"lines_check={doc.lines_check} missing_codes={len(doc.missing_codes)} "
            f"not_in_pdf={sum(len(line.not_in_pdf) for line in doc.lines)}"
        )
    return out


def _inside_repo(path: Path) -> bool:
    repo = machine.repo_root()
    return repo is not None and path.expanduser().resolve().is_relative_to(repo.resolve())


def _locked(paths: Sequence[Path]) -> int:
    """How many of the PDFs this machine may not open (no synthetic marker: they count as real)."""
    locked = 0
    for path in paths:
        try:
            machine.ensure_allowed(None, path, "confirmation PDF")
        except machine.MachineLockError:  # its message names the path: only the count is shown
            locked += 1
    return locked


def _report(
    args: argparse.Namespace,
    agent: IntakeAgent,
    after_reading: Callable[[], None],
    po_source: PoSource | None = None,
) -> int:
    """Read the PDFs `--repeat` times through the agent and print the counts."""
    data = {p.name: p.read_bytes() for p in args.pdfs}
    texts = [read_pdf(blob, name) for name, blob in data.items()]
    chosen = select_pdfs(texts, data, args.max_pdfs)
    print(f"pdfs: {len(data)} given, {len(chosen)} sent", file=sys.stderr)

    readings: list[ConfirmationReading] = []
    for _ in range(args.repeat):
        readings.append(agent.run(IntakeInput(chosen, args.email_date, args.timeout)).output)
        after_reading()
    first = readings[0]
    for row in summary(first):
        print(row)
    if args.out is not None:
        args.out.write_text(first.model_dump_json(indent=2), "utf-8")
        print("reading written to --out")
    for field in first.error_fields:  # path and error type only, never the values
        print(f"schema error: {field}", file=sys.stderr)
    for n, reading in enumerate(readings, 1):
        for row in checks(reading, n):
            print(row, file=sys.stderr)
    if args.repeat > 1:
        for row in stability(readings):
            print(row, file=sys.stderr)
    if po_source is not None and args.out is not None:
        found = check_reading(
            first,
            po_source,
            ship_days=(
                get_settings().confirmation_ship_days if args.ship_days is None else args.ship_days
            ),
            sender_accounts=frozenset(args.sender_account),
        )
        for row in check_rows(found):
            print(row)
        for row in check_counts(found, po_source):
            print(row, file=sys.stderr)
        check_path(args.out).write_text(
            json.dumps([_check_json(c) for c in found], indent=2), "utf-8"
        )
        print("check written next to --out")
    for n, reading in enumerate(readings, 1):
        if reading.tokens:
            print(f"tokens (reading {n}): input={reading.tokens[0]} output={reading.tokens[1]}")
    return 0 if all(r.status in ("ok", "no_pdf") for r in readings) else 1


def main(
    argv: Sequence[str] | None = None,
    extractor: PdfJsonExtractor | None = None,
    audit: AgentAudit | None = None,
    po_source: PoSource | None = None,
) -> int:
    """`extractor` (and its `audit`, `po_source`) is for the tests only: a fake, no lock, no
    database, no cloud. By default the cloud provider of the Intake agent, behind the lock and
    the guard."""
    args = parse_args(argv)
    if args.out is not None and _inside_repo(args.out):
        print("--out lies inside the repo: choose a path outside it.", file=sys.stderr)
        return 2
    if args.check and (args.out is None or (args.erp_parquet is None and po_source is None)):
        print("--check needs --out and --erp-parquet.", file=sys.stderr)
        return 2
    missing = [p for p in args.pdfs if not p.is_file()]
    if missing:
        print(f"{len(missing)} PDF path(s) not found (check the paths).", file=sys.stderr)
        return 2
    if extractor is not None:
        source = po_source or (ErpParquetPoSource.load(args.erp_parquet) if args.check else None)
        return _report(args, IntakeAgent(extractor, audit), lambda: None, source)

    locked = _locked(args.pdfs)
    if locked:
        print(
            f"{locked} PDF(s) refused by the machine lock: MACHINE={machine.current_machine()} "
            "opens real data only as MACHINE=silver, or as MACHINE=local under REAL_DATA_ROOT "
            "and outside the repo.",
            file=sys.stderr,
        )
        return 2
    source = None
    if args.check:
        erp = [args.erp_parquet / MOVORD, args.erp_parquet / TESTORD]
        if not all(p.is_file() for p in erp):
            print(f"--erp-parquet must hold {MOVORD} and {TESTORD}.", file=sys.stderr)
            return 2
        if _locked(erp):
            print("the ERP tables are refused by the machine lock (see MACHINE).", file=sys.stderr)
            return 2
        source = ErpParquetPoSource.load(args.erp_parquet)  # before any cloud call
    with db.session_scope() as session:
        # No audit, no call: the audit table is asked before the provider is built.
        try:
            session.execute(select(AuditLog.id).limit(1))
        except SQLAlchemyError as exc:
            session.rollback()
            print(
                f"the audit database is not usable ({type(exc).__name__}): check DATABASE_URL, "
                "that the database is up and migrated. No cloud call was made.",
                file=sys.stderr,
            )
            return 2
        try:
            provider = factory.cloud_provider("intake", get_settings(), model=args.model)
        except machine.CloudLockError as exc:  # names the agent and the setting, never a value
            print(str(exc), file=sys.stderr)
            return 2
        sink = DbAgentAudit(session, actor=AGENT_ACTOR, entity_type=CONFIRMATION_ENTITY)
        return _report(args, IntakeAgent(provider, sink), session.commit, source)


if __name__ == "__main__":
    sys.exit(main())
