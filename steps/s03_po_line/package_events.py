# Step 3 · PO line: writes the app's own `delay_events` into the night's package.
# Input -> output: emails + their stored readings (through a reader) + the package's po_lines ->
#   the Part A `delay_events` table of the package, contract-checked.
# Called by: innova_agent/nightly/runner.py, the `events` step (only with delay_events.source:
#   store).
"""The nightly `events` step (plan-app-email-pipeline.md S9).

With `delay_events.source: store` the package's `delay_events` are not exported from silver's
table: they are rebuilt whole every night by `build_delay_events` from the stored readings, as of
each email's send date. The table is written with `replace_table` and the whole package is then
checked against the contract, so a row that does not fit fails the night (and `current` stays).

The builder's inputs come through `EventInputs`, a small reader: every email sent on or before
the run's `as_of` (the same cut as extract's `after_as_of`), read or not (unread mail still feeds
the thread memory). `InMemoryEventInputs` serves tests.

The store-backed reader is `store_inputs.StoreEventInputs` (S8): the mail store gives the email
metadata (sender key, sender domain, thread, In-Reply-To, send time, own-PDF text), the readings
store the reading and its stored line numbers (`EmailInput.line_nos`: without them the builder
numbers lines 1..n by position, and a stored [1, 3, 4] would give other event keys than the
export, decisions 16 Nov). The nightly CLI builds it over `stores.root`
(`LazyStoreEventInputs`); a run without a reader fails the night loudly instead of writing an
empty table. So does a reader whose key has no reading in the whole store while there is mail: a
wrong `delay_events.reading_key` would otherwise publish an empty table as a quiet night.

Counts only: the step returns and logs numbers, never ids, codes, dates or text.
"""

from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path
from typing import Protocol

import pyarrow as pa

from innova_agent.machine import ensure_package_allowed
from steps.s01_email_in.package import replace_table
from steps.s02_delay_event.clean import contract_date_status
from steps.s03_po_line.delay_events import EVENT_COLUMNS, EmailInput, Row, build_delay_events
from steps.s03_po_line.link import PackageIndex
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.nightly.config import ExtractConfig


class EventsError(RuntimeError):
    """The events step cannot run. Messages name settings and counts, never data values."""


class EventInputs(Protocol):
    """What the builder reads: emails with their reading (None when not read)."""

    def emails(self, as_of: date) -> Iterable[EmailInput]:
        """Every email sent on or before `as_of`, read or not."""
        ...


class InMemoryEventInputs:
    """`EventInputs` over a fixed list (tests, and the shape the store reader must give)."""

    def __init__(self, emails: Iterable[EmailInput]) -> None:
        self._emails = tuple(emails)

    def emails(self, as_of: date) -> list[EmailInput]:
        return [e for e in self._emails if e.sent_at.date() <= as_of]


def events_table(rows: list[Row]) -> pa.Table:
    """The builder's rows as the Part A table, columns, types and values exactly as the contract
    (`explicit_pdf` is `explicit` there; the detail stays in the extraction store)."""
    try:
        return pa.Table.from_pylist(
            [
                {c: row[c] for c in EVENT_COLUMNS}
                | {"date_status": contract_date_status(row["date_status"])}
                for row in rows
            ],
            schema=cs.DELAY_EVENTS.schema,
        )
    except (KeyError, TypeError, ValueError, pa.ArrowException):
        # the message of a conversion error can quote a value: report the table only
        raise EventsError("builder rows do not fit the delay_events schema") from None


def _key_readings(inputs: EventInputs, emails: int) -> int | None:
    """The store-wide number of readings under the reader's key, None when the reader has no
    such count (`InMemoryEventInputs`). Refuses a key without any reading while there is mail."""
    counts = getattr(inputs, "counts", None)
    if not isinstance(counts, Mapping) or "readings_for_key" not in counts:
        return None
    for_key = int(counts["readings_for_key"])
    if for_key == 0 and emails:
        others = int(counts.get("reading_keys_in_store", 0))
        raise EventsError(
            f"no reading under delay_events.reading_key; the store holds {others} other key(s)"
        )
    return for_key


def write_delay_events(
    package: Path,
    inputs: EventInputs | None,
    extract_cfg: ExtractConfig | None,
    as_of: date,
    *,
    index: PackageIndex | None = None,
) -> dict[str, int]:
    """Rebuild `delay_events` into `package` from `inputs`; return counts only. `index` is the
    package's `PackageIndex` (po_lines and the item catalogue, never delay_events) when the
    caller keeps one over several days (`simulate --source store`); None = read it here."""
    if inputs is None:
        raise EventsError(
            "delay_events.source is store but no store reader was passed "
            "(innova-agent nightly builds it from stores.root)"
        )
    if extract_cfg is None:
        raise EventsError("delay_events.source store needs the extract section (linking, sender)")
    ensure_package_allowed(package)  # before any table or reading is read (MACHINE=laptop)
    given = list(inputs.emails(as_of))
    emails = [e for e in given if e.sent_at.date() <= as_of]  # a reader must never leak later mail
    for_key = _key_readings(inputs, len(emails))  # before the table is replaced
    if index is None:
        index = PackageIndex.load(package, extract_cfg.linking)
    result = build_delay_events(
        emails,
        index,
        extract_cfg.linking,
        extract_cfg.sender,
        own_domains=frozenset(extract_cfg.own_domains),
    )
    table = events_table(result.events)
    replace_table(package, cs.DELAY_EVENTS.name, table)
    checked = check_package(package)
    counts = result.counts
    return {
        **({} if for_key is None else {"readings_for_key": for_key}),
        "emails": len(emails),
        "emails_after_as_of": len(given) - len(emails),
        "emails_read": int(counts["emails_read"]),
        "lines": int(counts["lines"]),
        "usable_lines": int(counts["usable"]),
        "order_level_events": int(counts["order_level_events"]),
        "excluded": sum(int(v) for k, v in counts.items() if k.startswith("excluded_")),
        "delay_events": int(table.num_rows),
        "contract_warnings": len(checked.warnings),
    }
