# Step 3 · PO line: the store-backed reader of the events step: emails from the mail store with
#   their reading from the readings store, as of a date.
# Input -> output: mail.duckdb + readings.duckdb + a reading key (provider, model, prompt) + as_of
#   -> one EmailInput per email sent on or before as_of, in send order, read or not.
# Called by: innova_agent/nightly/simulate.py (`--source store`), innova_agent/nightly/cli.py
#   (`delay_events.source: store`).
"""`StoreEventInputs`: the `EventInputs` of `package_events.py` over our own stores (plan S8).

Per email sent on or before `as_of` (its Rome date, `messages.sent_date`), in send order:
- `sent_at` zoned Europe/Rome, so `sent_at.date()` is the Rome date (an email at 23:30 UTC on
  day D counts for D+1, as the store's `sent_date`);
- `in_reply_to` = the `email_id` of the parent's first stored copy, '' when the parent is not
  in the store (or later than `as_of`); when several stored messages share the parent's
  Message-ID, the latest one sent before the reply, preferring the reply's subject
  (`mail_store.parent_of`);
- `pdf_text` = the text of the email's OWN PDFs, never a forwarded one;
- `reading` = the latest successful reading of the key (`readings_latest`); the readings
  store's `message_id` column holds our `email_id`. Its lines are given in stored `line_no`
  order and `line_nos` carries those numbers, so a stored [1, 3, 4] keeps its event keys.
  The builder cleans the lines again: the model fields come back from the stored ones
  (`order_number_raw`, `item`, `new_date_model`, ...); cleaning a cleaned value gives the same
  value. A reading that no longer validates is given as unread and counted.

Mail without a send date cannot be placed in send order: skipped and counted. `counts` holds
the numbers of the last `emails` call; never ids, codes, dates or text. Two of them describe the
readings store as a whole, not the cut at `as_of`: `readings_for_key` (successful readings under
the reader's key) and `reading_keys_in_store`. With them the events step tells "nothing read
under this key" from "no delay today" (`package_events.write_delay_events`).
"""

import json
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from steps.s01_email_in.mail_store import MailStore, StoredEmail, parent_of
from steps.s02_delay_event.llm_v3 import V3Reading
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.delay_events import EmailInput
from steps.s03_po_line.package_events import EventsError
from steps.shared.stores.core import MigrationError

Row = dict[str, Any]

# V3Line field <- readings_store line column
_LINE_FROM = {
    "order_number": "order_number_raw",
    "item_code": "item",
    "supplier_item_code": "supplier_item_code",
    "quantity": "quantity",
    "unit": "unit",
    "old_date": "old_date",
    "new_date": "new_date_model",
    "date_kind": "date_kind",
    "qty_now": "qty_now",
    "date_now": "date_now",
    "qty_later": "qty_later",
    "date_later": "date_later",
}


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _text_list(value: Any) -> list[str]:
    """`order_numbers` / `supplier_refs` as stored: JSON text of a list, or one plain value."""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return [value] if value.strip() else []
    if isinstance(value, list | tuple):
        return [str(v) for v in value if v is not None]
    return [str(value)]


def reading_of(run: Row, lines: Sequence[Row]) -> V3Reading:
    """A stored reading as the builder takes it (ValidationError when it no longer fits)."""
    model_lines = []
    for line in lines:
        fields = {name: _iso(line.get(column)) for name, column in _LINE_FROM.items()}
        fields["date_kind"] = fields["date_kind"] or "unknown"
        model_lines.append(fields)
    return V3Reading.model_validate(
        {
            "event_type": run["event_type"],
            "sender_role": run["sender_role"],
            "affects_delivery": run["affects_delivery"],
            "reason_category": run["reason_category"],
            "reason_summary": run["reason_summary"] or "",  # never read nor printed
            "order_numbers": _text_list(run["order_numbers"]),
            "supplier_refs": _text_list(run["supplier_refs"]),
            "lines": model_lines,
            "proposed_date": _iso(run["proposed_date"]),
            "confidence": run["confidence"],
        }
    )


class StoreEventInputs:
    """`EventInputs` over the mail and readings stores, for one reading key."""

    def __init__(self, mail: MailStore, readings: ReadingsStore, key: ReadingKey) -> None:
        self._mail = mail
        self._readings = readings
        self._key = key
        self.counts: Counter[str] = Counter()
        # the stored lines per message: read once (a store simulation asks every day for all
        # mail sent by then, and this one query per read email was most of the reader's time).
        # The stores are open read-only, so no other process can change them meanwhile.
        self._lines: dict[str, list[Row]] = {}

    def emails(self, as_of: date) -> list[EmailInput]:
        counts: Counter[str] = Counter()
        stored = self._mail.dated_until(as_of)
        parents = self._mail.first_by_message_id(as_of)
        shared: dict[str, list[StoredEmail]] = {}
        for email in stored:
            if email.message_id:
                shared.setdefault(email.message_id, []).append(email)
        pdfs = self._mail.own_pdf_texts(as_of)
        runs = {r["message_id"]: r for r in self._readings.latest(self._key)}
        out: list[EmailInput] = []
        for email in stored:
            reading, line_nos = None, None
            run = runs.get(email.email_id)
            if run is not None:
                lines = self._lines.get(email.email_id)
                if lines is None:
                    lines = self._lines[email.email_id] = self._readings.lines(
                        self._key, email.email_id
                    )
                try:
                    reading = reading_of(run, lines)
                except ValidationError:
                    counts["readings_invalid"] += 1  # given as unread, like the replay
                else:
                    line_nos = tuple(int(line["line_no"]) for line in lines)
                    counts["emails_read"] += 1
            parent = parents.get(email.in_reply_to, "") if email.in_reply_to else ""
            copies = shared.get(email.in_reply_to, []) if parent else []
            if len(copies) > 1:  # a shared Message-ID: the copy this reply answers
                counts["replies_to_shared_id"] += 1
                parent = parent_of(copies, email.sent_at, email.subject) or parent
            counts["replies_resolved"] += bool(parent)
            counts["replies_unresolved"] += bool(email.in_reply_to) and not parent
            counts["with_own_pdf_text"] += bool(pdfs.get(email.email_id))
            out.append(
                EmailInput(
                    email_id=email.email_id,
                    sent_at=email.sent_at,
                    thread_id=email.thread_id,
                    in_reply_to=parent,
                    sender_key=email.sender_key,
                    sender_domain=email.sender_domain,
                    subject=email.subject,
                    body=email.body,
                    reading=reading,
                    line_nos=line_nos,
                    pdf_text=pdfs.get(email.email_id, ""),
                )
            )
        counts["emails"] = len(out)
        per_key = self._readings.key_counts()
        counts["readings_for_key"] = per_key.get(self._key, 0)
        counts["reading_keys_in_store"] = len(per_key)
        counts["emails_without_date"] = self._mail.undated()
        self.counts = counts
        return out


class LazyStoreEventInputs:
    """`StoreEventInputs` over two store files, opened read-only at the first `emails` call.

    The nightly's `extract` (`readings: v2`) writes the same files earlier in the same process,
    and DuckDB refuses a read-only connection while a read-write one is open; on the first night
    the files do not exist yet. Opening at the `events` step avoids both. Close it when the
    night ends."""

    def __init__(self, mail_path: Path, readings_path: Path, key: ReadingKey) -> None:
        self._paths = {"mail": mail_path, "readings": readings_path}
        self._key = key
        self._mail: MailStore | None = None
        self._readings: ReadingsStore | None = None
        self._inner: StoreEventInputs | None = None

    @property
    def counts(self) -> Counter[str]:
        return self._inner.counts if self._inner is not None else Counter()

    def emails(self, as_of: date) -> list[EmailInput]:
        if self._inner is None:
            for name, path in self._paths.items():
                if not path.is_file():
                    raise EventsError(
                        f"no {name} store under stores.root: run extract with readings v2 "
                        "(or readings-import) first"
                    )
            try:
                self._mail = MailStore.read_only(self._paths["mail"])
                self._readings = ReadingsStore.read_only(self._paths["readings"])
            except MigrationError:
                self.close()
                raise EventsError(
                    "a store's schema is behind the code; open it read-write first"
                ) from None
            self._inner = StoreEventInputs(self._mail, self._readings, self._key)
        return self._inner.emails(as_of)

    def close(self) -> None:
        for store in (self._mail, self._readings):
            if store is not None:
                store.close()
        self._mail = self._readings = None
        self._inner = None
