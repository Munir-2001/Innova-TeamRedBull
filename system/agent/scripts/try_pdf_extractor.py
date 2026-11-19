"""Manual check of the Anthropic PDF reader on one PDF. Never run by the tests or by make.

    ANTHROPIC_API_KEY=... uv run python scripts/try_pdf_extractor.py path/to/file.pdf

Sends the PDF to the Anthropic API (a cloud service: only with Innova's data agreement).
Prints only the JSON reading and the token counts, never the text of the PDF.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from steps.shared.llm.anthropic import DEFAULT_MODEL, AnthropicPdfExtractor

SYSTEM = (
    "You read order confirmations that suppliers send to a manufacturer. Report only what is "
    "written in the documents; never guess. Record the reading with the tool."
)
USER = (
    "Read the attached PDF. pages = number of pages. order_refs = the customer order numbers "
    "written in the document, exactly as written. n_lines = number of item lines. dates = the "
    "delivery or shipping date of each item line, as YYYY-MM-DD."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pages": {"type": "integer"},
        "order_refs": {"type": "array", "items": {"type": "string"}},
        "n_lines": {"type": "integer"},
        "dates": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["pages", "order_refs", "n_lines", "dates"],
    "additionalProperties": False,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read one PDF with the Anthropic PDF reader.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        print("ANTHROPIC_API_KEY is not set: export it in this shell first.", file=sys.stderr)
        return 2
    if not args.pdf.is_file():
        print("PDF not found (check the path).", file=sys.stderr)
        return 2

    extractor = AnthropicPdfExtractor(api_key, model=args.model, timeout_s=args.timeout)
    raw = extractor.extract_json_pdfs(
        SYSTEM, USER, [(args.pdf.name, args.pdf.read_bytes())], SCHEMA, args.timeout
    )
    print(json.dumps(json.loads(raw), indent=2, ensure_ascii=False))
    if extractor.last_tokens:
        print(f"tokens: input={extractor.last_tokens[0]} output={extractor.last_tokens[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
