# App (steps 2-3): the `innova-agent confirmation-check` command: one supplier order confirmation,
#   given as JSON, checked against its PO lines by the ported prototype code (no LLM, no DB).
# Input -> output: a JSON file (confirmation lines, PO lines, optional PDF text and email
#   updates) -> the verdict, checks and mismatches as JSON on stdout.
# Called by: innova_agent/cli.py (make confirmation-check).
"""Run the order-confirmation check (#53) on one confirmation, for testing the port by hand.

Input JSON:

    {"po_number": "...", "pdf_text": "...", "alt_text": "...",
     "lines": [{"customer_item_code": ..., "supplier_item_code": ..., "quantity": ...,
                "unit_price": ..., "discount_pct": ..., "delivery_date": "YYYY-MM-DD",
                "line_amount": ...}],
     "po_lines": [{"line_no": 1, "item": ..., "qty_ordered": ..., "unit_price": ...,
                   "discount_pct": ..., "d_original": "YYYY-MM-DD", "line_value": ...}] | null,
     "email_updates": [{"field": ..., "new_value": ..., "item_code": ..., "quantity": ...}]}

With `pdf_text`, each line is first verified against the text layer (step 2); then it is
compared with the PO lines (step 3). `po_lines: null` means the PO was not found. The verdict is
`matched`, `mismatch`, `to_check` (nothing differs, but a quantity, price or date was not
compared) or `not_checked` (no value could be compared); `text_verified` is false when
`pdf_text` is too short to be a text layer (a scanned PDF). `line_amount` and `line_value` are
optional and passed on only when given: they tell a gross price from a net one. Do not fill
`line_value` from `po_lines.line_value` (it is quantity × price on every line). Nothing is stored
or logged: the result goes to stdout only.
"""

import argparse
import dataclasses
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from steps.s02_delay_event.confirmation_verify import verify_confirmation
from steps.s03_po_line.confirmation_check import (
    ConfirmationLine,
    EmailUpdate,
    PoConfirmLine,
    check_confirmation,
    parse_date,
)

_LINE_FIELDS = {f.name for f in dataclasses.fields(ConfirmationLine)} - {
    "pdf_values",
    "email_quotes",
    "unread_updates",
    "unverified",
}


def _line(raw: dict[str, Any]) -> ConfirmationLine:
    data = {k: v for k, v in raw.items() if k in _LINE_FIELDS}
    if "delivery_date" in data:
        data["delivery_date"] = parse_date(data["delivery_date"])
    return ConfirmationLine(**data)


def _po_line(raw: dict[str, Any]) -> PoConfirmLine:
    data = dict(raw)
    data["d_original"] = parse_date(data.get("d_original"))
    return PoConfirmLine(**data)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dt.date):
        return value.isoformat()
    raise TypeError(f"not serialisable: {type(value).__name__}")


def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify (when PDF text is given) and check one confirmation; returns a JSON-able dict."""
    lines = [_line(r) for r in payload.get("lines", [])]
    notes: list[str] = []
    text_verified = True
    if payload.get("pdf_text") is not None:
        lines, report = verify_confirmation(lines, payload["pdf_text"], payload.get("alt_text", ""))
        notes = list(report.notes)
        text_verified = report.text_layer
    raw_po = payload.get("po_lines")
    po_lines = None if raw_po is None else [_po_line(r) for r in raw_po]
    updates = [EmailUpdate(**u) for u in payload.get("email_updates", [])]
    result = check_confirmation(
        lines,
        po_lines,
        updates,
        notes,
        po_number=str(payload.get("po_number", "")),
        text_verified=text_verified,
    )
    return dataclasses.asdict(result)


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "confirmation-check",
        help="check one order confirmation (JSON) against its PO lines; result on stdout",
    )
    p.add_argument("input", help="JSON file with lines, po_lines, optional pdf_text")
    p.set_defaults(func=_cmd)


def _cmd(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.input).read_text("utf-8"))
    json.dump(run(payload), sys.stdout, default=_jsonable, indent=2)
    sys.stdout.write("\n")
    return 0
