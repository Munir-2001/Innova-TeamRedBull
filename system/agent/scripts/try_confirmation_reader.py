"""Manual check of the confirmation reader on one email's PDFs. Never run by the tests or by make.

    cd system/agent
    ANTHROPIC_API_KEY=... uv run python scripts/try_confirmation_reader.py \\
        --email-date 2025-11-20 [--repeat 3] path/to/first.pdf [path/to/second.pdf ...]

Sends the selected PDFs to the Anthropic API (a cloud service: only with Innova's data agreement).
Prints the normalized reading as JSON (the first one with --repeat) and the tokens used.
Stderr also says, per document, its type, whether it is usable (and why not), the lines check
the NUMBER of Innova codes missing and of values not written in the PDF (never the codes or
the values), and whether the reading was retried.
With --repeat N (at most 5) the same PDFs are read N times and stderr says, per field, whether
the value was the same in every reading: field names and line numbers only, never the values.
Writes no file and logs nothing.
"""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from steps.confirmations.read import (
    MAX_PDFS,
    ConfirmationDocument,
    ConfirmationLine,
    ConfirmationReading,
    read_confirmation,
    select_pdfs,
)
from steps.s01_email_in.attachments import read_pdf
from steps.shared.llm.anthropic import DEFAULT_MODEL, AnthropicPdfExtractor, PdfJsonExtractor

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


def _repeat(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_REPEAT:
        raise argparse.ArgumentTypeError(f"--repeat must be between 1 and {MAX_REPEAT}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read one email's confirmation PDFs.")
    parser.add_argument("pdfs", nargs="+", type=Path)
    parser.add_argument("--email-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-pdfs", type=int, default=MAX_PDFS)
    parser.add_argument("--repeat", type=_repeat, default=1, help=f"read N times (1-{MAX_REPEAT})")
    return parser.parse_args(argv)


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


def summary(reading: ConfirmationReading, n: int = 1) -> list[str]:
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


def main(argv: Sequence[str] | None = None, extractor: PdfJsonExtractor | None = None) -> int:
    """`extractor` is for the tests only (a fake); by default the Anthropic one, with the key."""
    args = parse_args(argv)
    if extractor is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            print("ANTHROPIC_API_KEY is not set: export it in this shell first.", file=sys.stderr)
            return 2
        extractor = AnthropicPdfExtractor(api_key, model=args.model, timeout_s=args.timeout)
    missing = [p for p in args.pdfs if not p.is_file()]
    if missing:
        print(f"{len(missing)} PDF path(s) not found (check the paths).", file=sys.stderr)
        return 2

    data = {p.name: p.read_bytes() for p in args.pdfs}
    texts = [read_pdf(blob, name) for name, blob in data.items()]
    chosen = select_pdfs(texts, data, args.max_pdfs)
    print(f"pdfs: {len(data)} given, {len(chosen)} sent", file=sys.stderr)

    readings = [
        read_confirmation(chosen, args.email_date, extractor, args.timeout)
        for _ in range(args.repeat)
    ]
    first = readings[0]
    print(first.model_dump_json(indent=2))
    for field in first.error_fields:  # path and error type only, never the values
        print(f"schema error: {field}", file=sys.stderr)
    for n, reading in enumerate(readings, 1):
        for row in summary(reading, n):
            print(row, file=sys.stderr)
    if args.repeat > 1:
        for row in stability(readings):
            print(row, file=sys.stderr)
    for n, reading in enumerate(readings, 1):
        if reading.tokens:
            tokens = f"input={reading.tokens[0]} output={reading.tokens[1]}"
            print(f"tokens (reading {n}): {tokens}", file=sys.stderr)
    return 0 if all(r.status in ("ok", "no_pdf") for r in readings) else 1


if __name__ == "__main__":
    sys.exit(main())
