# Step 9 · Proposal: package copies for the eval cases the default synthetic package cannot show.
# Input -> output: package -> edited copies.
# Called by: s09_proposal/cases.py.
"""Synthetic package copies for the eval cases the default package cannot show (#11, §8).

The default synthetic package has no supplier with a poor late share and a single
medium-confidence event (already a named case). Two copies fix one fact each and change nothing
else; the case records them as `package: "copy:<kind>"` and the test rebuilds them the same way:

- `copy:poor_supplier`: the delayed line's supplier gets late receipts. Every line of that supplier
  received before the event's email date, not already late, gets `d_original` = receipt
  - `POOR_LATE_DAYS` (kept >= `d_order`). Only received lines move, so the event's own demands,
  supply and impact do not change; only `supplier_history` sees a poor supplier.
- `copy:low_confidence`: the event's `delay_events` row gets `match_confidence = 'medium'`.

Only synthetic packages are copied (the manifest flag), and only into `out_dir`: the source is
never written.
"""

import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from steps.shared.contract import schema as cs
from steps.shared.data.base import norm, norm_key

COPY_POOR_SUPPLIER = "copy:poor_supplier"
COPY_LOW_CONFIDENCE = "copy:low_confidence"
COPY_KINDS = (COPY_POOR_SUPPLIER, COPY_LOW_CONFIDENCE)
POOR_LATE_DAYS = 8
"""Days between the moved original promise and the receipt: late by the > 7 days rule."""

Row = dict[str, Any]
Key = tuple[str, str, str, str]


class CopyError(ValueError):
    """The copy cannot be made (real package, unknown kind, target not found)."""


def _require_synthetic(package_dir: Path) -> None:
    manifest = package_dir / cs.CONTRACT_DIR / cs.MANIFEST
    loaded = json.loads(manifest.read_text("utf-8")) if manifest.is_file() else {}
    if not (isinstance(loaded, dict) and loaded.get("synthetic") is True):
        raise CopyError("only a synthetic package can be copied for the eval cases")


def _key(row: Row) -> Key:
    return norm_key((str(row["a"]), str(row["s"] or ""), str(row["n"]), str(row["r"])))


def _rewrite(path: Path, change: Any) -> int:
    """Rewrite one parquet table in place (inside the copy) with `change(row) -> row | None`
    (None = unchanged); the schema and the row count stay the same. Returns rows changed."""
    table = pq.read_table(path)
    rows, changed = table.to_pylist(), 0
    out = []
    for row in rows:
        new = change(row)
        changed += new is not None
        out.append(new if new is not None else row)
    pq.write_table(pa.Table.from_pylist(out, schema=table.schema), path)
    return changed


def _target_row(root: Path, email_id: str, line_no: int, key: Key) -> Row:
    rows = pq.read_table(root / cs.DELAY_EVENTS.file).to_pylist()
    found = [
        r
        for r in rows
        if norm(str(r["email_id"])) == norm(email_id)
        and int(r["line_no"]) == line_no
        and _key(r) == key
    ]
    if len(found) != 1:
        raise CopyError(f"copy target: {len(found)} delay_events rows match, expected 1")
    target: Row = found[0]
    return target


def _low_confidence(root: Path, target: Row) -> int:
    def change(row: Row) -> Row | None:
        return {**row, "match_confidence": "medium"} if _same_event(row, target) else None

    return _rewrite(root / cs.DELAY_EVENTS.file, change)


def _same_event(row: Row, target: Row) -> bool:
    return (
        row["email_id"] == target["email_id"]
        and row["line_no"] == target["line_no"]
        and _key(row) == _key(target)
    )


def _poor_supplier(root: Path, target: Row) -> int:
    supplier, as_of = norm(str(target["po_supplier"])), target["sent_date"]

    def change(row: Row) -> Row | None:
        received: date | None = row["d_received"]
        if norm(str(row["supplier"])) != supplier or received is None or received >= as_of:
            return None
        moved = received - timedelta(days=POOR_LATE_DAYS)
        if received - row["d_original"] > timedelta(days=7) or moved < row["d_order"]:
            return None
        return {**row, "d_original": moved}

    return _rewrite(root / cs.PO_LINES.file, change)


def make_copy(
    package_dir: Path, out_dir: Path, kind: str, email_id: str, line_no: int, key: Key
) -> Path:
    """Copy the synthetic package at `package_dir` to `out_dir` and apply `kind` to the event
    (`email_id`, `line_no`, PO key). Returns `out_dir` (a package folder)."""
    if kind not in COPY_KINDS:
        raise CopyError(f"unknown copy kind: {kind}")
    _require_synthetic(package_dir)
    shutil.rmtree(out_dir, ignore_errors=True)
    shutil.copytree(package_dir / cs.CONTRACT_DIR, out_dir / cs.CONTRACT_DIR)
    root = out_dir / cs.CONTRACT_DIR
    target = _target_row(root, email_id, line_no, norm_key(key))
    changed = (_poor_supplier if kind == COPY_POOR_SUPPLIER else _low_confidence)(root, target)
    if changed == 0:
        raise CopyError(f"{kind}: nothing to change for the target event")
    return out_dir
