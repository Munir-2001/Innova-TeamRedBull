# Shared (steps 3-9): the stable key of a delay event, the same on every night's run.
# Input -> output: email id, line number, scope, PO line -> event_key.
# Called by: s03_po_line/events.py, s08_supplier_score/predicted.py, the app (audit log, API).
"""The stable event key (owner, 16 Nov 2026; docs/reference/decisions.md).

`event_id` is a row number over (sent_date, email_id, line_no, a, n, r): one new event for an
older email shifts every later id when linking is recomputed. The key depends on the event alone:

- line-level event: `<email_id>|<line_no>` (one line event per email line);
- order-level event: `<email_id>|<line_no>|<a>|<s>|<n>|<r>` (one email line fans out to every
  open line of the order, so the PO line is part of the key).

Codes are compared with `upper(trim())`, so they are written that way; a missing `s` is `''`.
The key always holds a `|`, so it never equals an old audit row keyed by a bare event id.
"""

from collections.abc import Mapping
from typing import Any

SEPARATOR = "|"


def _code(value: object) -> str:
    return "" if value is None else str(value).strip().upper()


def event_key(
    email_id: str,
    line_no: int,
    event_scope: str | None,
    a: object = None,
    s: object = None,
    n: object = None,
    r: object = None,
) -> str:
    """The stable key of one delay event (see the module doc)."""
    parts = [str(email_id).strip(), str(int(line_no))]
    if event_scope == "order":
        if n is None:
            raise ValueError("an order-level event key needs its PO line")
        parts += [_code(a), _code(s), _code(n), _code(r)]
    return SEPARATOR.join(parts)


def event_key_of(row: Mapping[str, Any]) -> str:
    """`event_key` of an event row (`delay_events` or the engine's `events` shape)."""
    if row.get("email_id") is None or row.get("line_no") is None:
        raise ValueError("an event key needs the email id and the line number")
    return event_key(
        str(row["email_id"]),
        int(row["line_no"]),
        row.get("event_scope"),
        row.get("a"),
        row.get("s"),
        row.get("n"),
        row.get("r"),
    )
