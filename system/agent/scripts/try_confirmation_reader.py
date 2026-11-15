"""Manual check of the confirmation reader on one email's PDFs. Never run by the tests or by make.

    cd system/agent
    ANTHROPIC_API_KEY=... uv run python scripts/try_confirmation_reader.py \\
        --email-date 2025-11-20 path/to/first.pdf [path/to/second.pdf ...]

Sends the selected PDFs to the Anthropic API (a cloud service: only with Innova's data agreement).
Prints the normalized reading as JSON and the tokens used. Writes no file and logs nothing.
"""

import argparse
import os
import sys
from datetime import date
from pathlib import Path

from steps.confirmations.read import MAX_PDFS, read_confirmation, select_pdfs
from steps.s01_email_in.attachments import read_pdf
from steps.shared.llm.anthropic import DEFAULT_MODEL, AnthropicPdfExtractor


def main() -> int:
    parser = argparse.ArgumentParser(description="Read one email's confirmation PDFs.")
    parser.add_argument("pdfs", nargs="+", type=Path)
    parser.add_argument("--email-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-pdfs", type=int, default=MAX_PDFS)
    args = parser.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        print("ANTHROPIC_API_KEY is not set: export it in this shell first.", file=sys.stderr)
        return 2
    missing = [p for p in args.pdfs if not p.is_file()]
    if missing:
        print(f"{len(missing)} PDF path(s) not found (check the paths).", file=sys.stderr)
        return 2

    data = {p.name: p.read_bytes() for p in args.pdfs}
    texts = [read_pdf(blob, name) for name, blob in data.items()]
    chosen = select_pdfs(texts, data, args.max_pdfs)
    print(f"pdfs: {len(data)} given, {len(chosen)} sent", file=sys.stderr)

    extractor = AnthropicPdfExtractor(api_key, model=args.model, timeout_s=args.timeout)
    reading = read_confirmation(chosen, args.email_date, extractor, args.timeout)
    print(reading.model_dump_json(indent=2))
    for field in reading.error_fields:  # path and error type only, never the values
        print(f"schema error: {field}", file=sys.stderr)
    if reading.tokens:
        print(f"tokens: input={reading.tokens[0]} output={reading.tokens[1]}", file=sys.stderr)
    return 0 if reading.status in ("ok", "no_pdf") else 1


if __name__ == "__main__":
    sys.exit(main())
