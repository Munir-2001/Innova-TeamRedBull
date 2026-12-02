# Step 3 · PO line: the nightly `confirmations` step: every stored confirmation reading of an email
#   sent by as_of, not yet checked under this version of the rules, compared with its PO.
# Input -> output: confirmations.duckdb readings + the night's contract package (+ the readings
#   store, for counts) -> confirmation_checks rows (one per document) and the step's counts.
# Called by: innova_agent/nightly/runner.py (`confirmations:` section),
#   innova_agent/confirmations_cli.py, innova_agent/fixtures/confirmations.py.
"""The confirmations step: stored readings → `confirmation_bridge.check_reading` → stored checks.

No LLM is called here. The readings were stored before (`ConfirmationsStore.insert_reading`: an
import of the reader's files, later the reader itself); this step only compares them with the
PO, in plain code, and stores the result in our own store, never in an original.

Per reading of an email sent on or before `as_of` (Rome date, as the events step), not yet
checked under `CHECK_VERSION`:
1. a reading that failed (`status` not ok) or holds no document: one row, `to_check`, reason
   `reading_<status>` / `no_documents`, so it is shown and never checked again under this
   version;
2. else `check_reading` (unchanged: its rules, `date_tolerance_days` and the engine's arrival
   rule are the bridge's; the ship days are the app's CONFIRMATION_SHIP_DAYS, default 0, unless
   the caller passes an engine) against the night's package, restricted to the PO lines ordered
   on or before the email's day (`KnownBy`: a confirmation cannot be about a later order); one
   row per document with the order found, its supplier, the verdict and the fields that differ
   (`FIELD_OF_KIND`), and the result as JSON (differences with PO and confirmed values; no
   email quote).

The email's sender accounts are not passed (unknown here): every supplier's order of the number
counts, and the bridge's choice by items applies. Idempotent: rows are keyed by reading,
document and `CHECK_VERSION`; a rerun stores nothing new, and a crash loses only the reading
being written. With a readings store and its key, `confirmation_emails` counts the emails the
LLM reading classed `order_confirmation` and `confirmation_emails_not_read` those without a
stored PDF reading (they wait for the reader). Counts only, never a code, value or text.
"""

import dataclasses
import datetime as dt
import json
from collections import Counter
from collections.abc import Collection
from pathlib import Path
from typing import Any

from innova_agent.config import get_settings
from steps.confirmations.read import ConfirmationReading
from steps.s01_email_in.package import read_manifest
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.confirmation_bridge import (
    ContractPoSource,
    DocumentCheck,
    OrderRow,
    check_reading,
)
from steps.s03_po_line.confirmation_check import ConfirmationConfig, PoConfirmLine
from steps.s03_po_line.confirmations_store import ConfirmationsStore, ReadingId, Row
from steps.shared.engine.schema import EngineConfig

# Bump when the check's or the bridge's rules change: the next night checks every reading again
# under the new version, and the rows of the old one stay (insert-only).
CHECK_VERSION = "check-v4"
CONFIRMATION_EVENT = "order_confirmation"  # the v3 reading's event type of a confirmation email
# The check's mismatch kinds -> the field the Confirmations list names.
FIELD_OF_KIND = {
    "quantity": "quantity",
    "price": "price",
    "date": "date",
    "wrong_item": "item",
    "extra_line": "line",
    "missing_line": "line",
    "po_not_found": "po",
}


class KnownBy:
    """A PO source cut to the lines ordered on or before `day` (an unknown order date is kept):
    replay-safe, a confirmation is never matched to an order entered after its email."""

    def __init__(self, source: ContractPoSource, day: dt.date) -> None:
        self.source, self.day = source, day

    def _lines(self, a: str, n: str) -> list[Any]:
        return [
            p
            for p in self.source.index.by_order.get((a.strip(), int(n)), [])
            if p.d_order is None or p.d_order <= self.day
        ]

    def orders(self, n: int, years: Collection[int] | None) -> list[OrderRow]:
        return [o for o in self.source.orders(n, years) if self._known(o[0], o[1], o[2])]

    def _known(self, a: str, s: str, n: str) -> bool:
        return any(p.s == s and p.n == n for p in self._lines(a, n))

    def po_lines_of(self, a: str, s: str, n: str) -> list[PoConfirmLine]:
        known = {_line_no(p.r) for p in self._lines(a, n) if (p.a, p.s, p.n) == (a, s, n)}
        return [line for line in self.source.po_lines_of(a, s, n) if line.line_no in known]

    def supplier_of(self, a: str, s: str, n: str) -> str | None:
        for p in self._lines(a, n):
            if (p.a, p.s, p.n) == (a, s, n):
                return str(p.supplier)
        return None


def _line_no(r: str) -> int:
    return int(r) if str(r).strip().isdigit() else 0


def _json_default(value: object) -> str:
    if isinstance(value, dt.date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def result_json(check: DocumentCheck) -> str | None:
    """The check's result as stored: verdict, differences, per-field checks, notes, totals. The
    email quote of a mismatch is left out (the bridge never sets one; a later caller might)."""
    result = check.result
    if result is None:
        return None
    payload = {
        "verdict": result.verdict,
        "severity": result.severity,
        "mismatches": [
            {k: v for k, v in dataclasses.asdict(m).items() if k != "quote"}
            for m in result.mismatches
        ],
        "checks": [dataclasses.asdict(c) for c in result.checks],
        "notes": list(result.notes),
        "totals": dataclasses.asdict(result.totals),
        "n_ok": result.n_ok,
        "n_unknown": result.n_unknown,
    }
    return json.dumps(payload, default=_json_default)


def fields_of(check: DocumentCheck) -> list[str]:
    """The fields that differ, in a fixed order (quantity, price, date, item, line, po)."""
    if check.result is None:
        return []
    found = {FIELD_OF_KIND.get(m.kind, m.kind) for m in check.result.mismatches}
    order = list(dict.fromkeys(FIELD_OF_KIND.values()))
    return [f for f in order if f in found] + sorted(found - set(order))


def check_rows(
    reading_id: ReadingId,
    sent: dt.date,
    reading: ConfirmationReading,
    source: ContractPoSource,
    *,
    engine: EngineConfig,
    cfg: ConfirmationConfig | None,
    base: Row,
) -> list[Row]:
    """The rows of one reading: one per document, or one `to_check` row when the reading failed
    or holds no document. `base` carries the run's columns (run, package date, synthetic)."""
    email_id, model, prompt = reading_id
    key = {
        "email_id": email_id,
        "model": model,
        "prompt_version": prompt,
        "check_version": CHECK_VERSION,
        "sent_date": sent,
        **base,
    }
    if reading.status != "ok" or not reading.documents:
        reason = f"reading_{reading.status}" if reading.status != "ok" else "no_documents"
        return [{**key, "doc_index": -1, "status": "to_check", "reason": reason}]
    known = KnownBy(source, sent)
    rows = []
    for doc in check_reading(
        reading, known, ship_days=engine.ship_days, workdays=engine.workdays, cfg=cfg
    ):
        po = doc.po_key
        result = doc.result
        rows.append(
            {
                **key,
                "doc_index": doc.index,
                "status": doc.status,
                "reason": doc.reason,
                "po_a": po[0] if po else None,
                "po_s": po[1] if po else None,
                "po_n": po[2] if po else None,
                "po_number": doc.po_number or None,
                "supplier": known.supplier_of(*po) if po else None,
                "verdict": result.verdict if result else None,
                "severity": result.severity if result else None,
                "fields": ",".join(fields_of(doc)) or None,
                "n_mismatches": len(result.mismatches) if result else None,
                "n_ok": result.n_ok if result else None,
                "n_unknown": result.n_unknown if result else None,
                "result_json": result_json(doc),
                "notes": ",".join(doc.notes) or None,
            }
        )
    return rows


def classed_confirmations(readings: Path, key: ReadingKey, as_of: dt.date) -> set[str]:
    """Emails (mail store ids) the LLM reading under `key` classed as an order confirmation,
    sent on or before `as_of`."""
    with ReadingsStore.read_only(readings) as store:
        rows = store.latest(key)
    return {
        r["message_id"]
        for r in rows
        if r.get("event_type") == CONFIRMATION_EVENT
        and r.get("sent_date") is not None
        and r["sent_date"] <= as_of
    }


def run_confirmations(
    store_path: Path,
    package_dir: Path,
    as_of: dt.date,
    *,
    run_id: str,
    synthetic: bool,
    engine: EngineConfig | None = None,
    cfg: ConfirmationConfig | None = None,
    readings: Path | None = None,
    reading_key: ReadingKey | None = None,
) -> dict[str, int]:
    """Check every stored reading not yet checked under `CHECK_VERSION` (see the module
    docstring) and return the counts. Reads the package read-only; writes only `store_path`.
    `engine` None = the app's confirmation ship days (CONFIRMATION_SHIP_DAYS, default 0: a ship
    date as given)."""
    engine = engine or EngineConfig(ship_days=get_settings().confirmation_ship_days)
    manifest = read_manifest(package_dir)
    export_date = manifest.get("export_date")
    base: Row = {
        "run_id": run_id,
        "package_export_date": dt.date.fromisoformat(export_date) if export_date else None,
        "synthetic": synthetic,
    }
    counts: Counter[str] = Counter()
    source: ContractPoSource | None = None
    with ConfirmationsStore(store_path) as store:
        done = store.checked(CHECK_VERSION)
        stored = store.readings_until(as_of)
        counts["readings"] = len(stored)
        for reading_id, sent, reading in stored:
            if reading_id in done:
                counts["already_checked"] += 1
                continue
            if source is None:  # loaded once, and only when there is work
                source = ContractPoSource.load(package_dir)
            rows = check_rows(reading_id, sent, reading, source, engine=engine, cfg=cfg, base=base)
            store.insert_checks(rows)
            counts["checked_now"] += 1
            for row in rows:
                counts["documents"] += 1
                counts[f"status_{row['status']}"] += 1
                if row.get("verdict"):
                    counts[f"verdict_{row['verdict']}"] += 1
                for field in (row.get("fields") or "").split(","):
                    if field and row.get("verdict") == "mismatch":
                        counts[f"mismatch_{field}"] += 1
        read_ids = store.read_email_ids()
    if readings is not None and reading_key is not None and readings.is_file():
        classed = classed_confirmations(readings, reading_key, as_of)
        counts["confirmation_emails"] = len(classed)
        counts["confirmation_emails_not_read"] = len(classed - read_ids)
    return dict(counts)
