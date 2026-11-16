"""Synthetic labelling sheets (4 xlsx parts + key csv) with hand-computed expectations.

All ids, items, orders and notes are invented. Expected numbers are in `EXPECTED`.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook

from steps.s02_delay_event.labels.read import HUMAN_COLUMNS, READ_ONLY_COLUMNS

EXCEL_EPOCH = date(1899, 12, 30)


def excel_serial(d: date) -> int:
    return (d - EXCEL_EPOCH).days


def key_row(sid: str, stratum: str, llm: str, v3: str, **extra: str) -> dict[str, str]:
    base = dict.fromkeys(READ_ONLY_COLUMNS, "")
    num = sid[1:]
    return {
        **base,
        "sample_id": sid,
        "stratum": stratum,
        "email_id": f"EM-{num}",
        "llm_event_type": llm,
        "llm_v3_event_type": v3,
        "linked_po_lines": f"POL-{num}-1",
        "in_delay_events": "false",
        **extra,
    }


# fmt: off
KEY_ROWS: list[dict[str, str]] = [
    key_row("S001", "A", "delay_notice", "delay_notice", in_delay_events="true",
            llm_order_numbers="PO-000123; PO-000124", llm_items="ITEM-A1, ITEM-B2",
            llm_new_date="2026-03-10",
            llm_lines='[{"line": 1, "qty": 1234.5}, {"line": 2, "qty": 10}]'),
    key_row("S002", "A", "new_delivery_date", "other", in_delay_events="true",
            llm_order_numbers='["PO-0045", "PO-0077"]', llm_items="ITEM-C3",
            llm_new_date="2026-03-11", llm_lines="500 pcs"),
    key_row("S003", "A", "delay_notice", "delay_notice"),
    key_row("S004", "A", "order_confirmation", "delay_notice",
            llm_order_numbers="PO 900", llm_new_date="2026-04-01", llm_lines="100"),
    key_row("S005", "B", "other", "other"),
    key_row("S006", "B", "partial_delivery", "partial_delivery", in_delay_events="true",
            llm_order_numbers="PO-1|PO-2", llm_new_date="2026-05-05",
            llm_lines='{"lines": [{"qty": "12,5"}]}'),
    key_row("S007", "B", "other", "other"),
    key_row("S008", "B", "delay_notice", "delay_notice"),
    key_row("S009", "B", "other", "other"),
    key_row("S010", "A", "delay_notice", "delay_notice", in_delay_events="true"),
    key_row("S011", "B", "delay_notice", "delay_notice"),
    key_row("S012", "B", "other", "other"),
]


def human(**values: object) -> dict[str, object]:
    return {c: values.get(c) for c in (*HUMAN_COLUMNS, "reviewer")}


# Human answers per (part, sample_id). Part 1 wins on overlaps (S003, S010).
PARTS: dict[int, list[tuple[str, dict[str, object]]]] = {
    1: [
        ("S001", human(H_is_delay="Y", H_event_type="Delay_Notice ", H_order_number="po-123",
                       H_item="item-b2 ", H_new_date=datetime(2026, 3, 10),
                       H_quantity="1.234,5", H_po_link_correct="Y", H_llm_correct="Y",
                       H_notes="note-secret-1", reviewer="reviewer-alpha")),
        ("S002", human(H_is_delay="Y", H_event_type="delay_notice", H_order_number="PO-45",
                       H_item="ITEM-C4", H_new_date="11/03/2026", H_quantity=500,
                       H_po_link_correct="Y", H_llm_correct="partly", reviewer="reviewer-alpha")),
        ("S003", human(H_is_delay="N", H_po_link_correct="N", H_llm_correct="N",
                       reviewer="reviewer-alpha")),
        ("S004", human(H_is_delay="Y", H_event_type="delay_notice", H_order_number="PO 900",
                       H_new_date="2026-04-02", H_quantity="99", H_po_link_correct="no_link",
                       H_llm_correct="N", reviewer="reviewer-alpha")),
        ("S010", human(H_is_delay="Y", H_event_type="?", H_po_link_correct="Y",
                       H_llm_correct="partly", reviewer="reviewer-alpha")),
    ],
    2: [
        ("S005", human(H_is_delay="N", H_po_link_correct="?", H_llm_correct="Y",
                       reviewer="reviewer-beta")),
        ("S006", human(H_is_delay="Y", H_event_type="partial_delivery", H_order_number="PO-3",
                       H_new_date=excel_serial(date(2026, 5, 5)), H_quantity="12.5",
                       H_po_link_correct="N", H_llm_correct="Y", reviewer="reviewer-beta")),
        ("S007", human(H_is_delay="?", H_llm_correct="?", reviewer="reviewer-beta")),
        ("S008", human()),
        ("S009", human(H_is_delay="N", H_po_link_correct="Y", H_llm_correct="Y",
                       reviewer="reviewer-beta")),
        ("S011", human(H_is_delay="Y", H_po_link_correct="Y", H_llm_correct="Y",
                       H_notes="note-secret-2", reviewer="reviewer-beta")),
    ],
    3: [
        ("S010", human(H_is_delay="N", H_po_link_correct="N", reviewer="reviewer-gamma")),
        ("S003", human(H_is_delay="N", H_po_link_correct="N", reviewer="reviewer-gamma")),
    ],
    4: [
        ("S011", human(H_is_delay="Y", H_po_link_correct="Y", reviewer="reviewer-delta")),
        ("S012", human(H_is_delay="N", H_llm_correct="Y", reviewer="reviewer-delta")),
    ],
}
# fmt: on

# Read-only cells the labeller overwrote (sheet value differs from the key).
SHEET_EDITS: dict[tuple[int, str], dict[str, str]] = {
    (4, "S012"): {"llm_event_type": "delay_notice"}
}

SECRET_STRINGS: tuple[str, ...] = (
    *(r["sample_id"] for r in KEY_ROWS),
    *(r["email_id"] for r in KEY_ROWS),
    *(r["linked_po_lines"] for r in KEY_ROWS),
    "PO-000123",
    "PO-0045",
    "PO 900",
    "PO-45",
    "po-123",
    "ITEM-A1",
    "ITEM-B2",
    "ITEM-C3",
    "ITEM-C4",
    "note-secret-1",
    "note-secret-2",
    "reviewer-alpha",
    "reviewer-beta",
    "reviewer-gamma",
    "reviewer-delta",
)


def write_key(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(READ_ONLY_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_part(
    path: Path,
    rows: list[tuple[str, dict[str, object]]],
    key: dict[str, dict[str, str]],
    edits: dict[str, dict[str, str]],
    columns: list[str],
) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(columns)
    for sid, answers in rows:
        merged: dict[str, object] = {**key[sid], **edits.get(sid, {}), **answers}
        ws.append([merged.get(c) for c in columns])
    wb.save(path)
    return path


def default_columns(part: int) -> list[str]:
    cols = [*READ_ONLY_COLUMNS, *HUMAN_COLUMNS, "reviewer"]
    # Part 2 has its columns in another order and an extra column: both must be fine.
    return [*reversed(cols), "extra_col"] if part == 2 else cols


def mark_synthetic(folder: Path) -> None:
    """The marker MACHINE=laptop needs before label-score reads a folder."""
    (folder / "MANIFEST.json").write_text('{"synthetic": true}\n', encoding="utf-8")


def build_labelling_set(root: Path) -> tuple[Path, Path]:
    """Write the 4 parts into `root/sheets` and the key into `root/labelling_key.csv`."""
    sheets = root / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    mark_synthetic(sheets)
    key = {r["sample_id"]: r for r in KEY_ROWS}
    for part, rows in PARTS.items():
        edits = {sid: e for (p, sid), e in SHEET_EDITS.items() if p == part}
        write_part(
            sheets / f"labelling_part{part}_synthetic.xlsx", rows, key, edits, default_columns(part)
        )
    return sheets, write_key(root / "labelling_key.csv", KEY_ROWS)
