"""Load the labelling sheets and the key, normalise every cell to text.

Nothing here prints or logs a cell: errors name only files and columns.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

READ_ONLY_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "stratum",
    "email_id",
    "llm_event_type",
    "llm_v3_event_type",
    "llm_order_numbers",
    "llm_items",
    "llm_new_date",
    "llm_lines",
    "linked_po_lines",
    "in_delay_events",
)
# optional key columns: `prompt_version` of the reading in the llm_* columns (v3, v3pdf), so the
# scores of two prompts are never mixed
KEY_EXTRA_COLUMNS: tuple[str, ...] = ("prompt_version",)
HUMAN_COLUMNS: tuple[str, ...] = (
    "H_is_delay",
    "H_event_type",
    "H_order_number",
    "H_item",
    "H_new_date",
    "H_quantity",
    "H_po_link_correct",
    "H_llm_correct",
    "H_notes",
)
REVIEWER_COLUMN = "reviewer"
SAMPLE_ID = "sample_id"
SHEET_GLOB = "labelling_part[1-4]*.xlsx"
PARTS: tuple[int, ...] = (1, 2, 3, 4)

_PART_RE = re.compile(r"labelling_part([1-4])")


@dataclass(frozen=True)
class LabelRow:
    """One sheet row: read-only values from the key, human values from the sheet."""

    sample_id: str
    part: int
    key: dict[str, str]
    human: dict[str, str]
    reviewer: str

    @property
    def is_labelled(self) -> bool:
        return any(self.human.get(c, "") for c in HUMAN_COLUMNS)


@dataclass(frozen=True)
class LoadedSample:
    rows: list[LabelRow]  # one per sample_id: the first labeller (by part)
    overlaps: list[tuple[LabelRow, LabelRow]]  # first two labellers of a shared sample
    rows_per_part: dict[int, int]
    duplicate_samples: int  # sample_ids found in more than one part
    duplicates_within_part: int  # extra rows of a sample_id inside one part
    sheet_edit_warnings: int  # read-only cells that differ from the key
    rows_not_in_key: int
    reviewers: int


def cell_to_text(value: object) -> str:
    """Excel cell → stripped text. Dates become ISO, integral floats lose `.0`."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def load_key(path: Path) -> dict[str, dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or SAMPLE_ID not in reader.fieldnames:
            raise ValueError(f"{path.name}: no {SAMPLE_ID} column")
        key: dict[str, dict[str, str]] = {}
        for raw in reader:
            row = {k: (v or "").strip() for k, v in raw.items() if k}
            sid = row.get(SAMPLE_ID, "")
            if sid and sid not in key:
                key[sid] = row
        return key


def part_number(path: Path) -> int:
    match = _PART_RE.match(path.name)
    if match is None:
        raise ValueError(f"{path.name}: not a labelling_part file")
    return int(match.group(1))


def find_sheets(sheets_dir: Path) -> list[tuple[int, Path]]:
    found = [(part_number(p), p) for p in sheets_dir.glob(SHEET_GLOB) if p.is_file()]
    return sorted(found, key=lambda pp: (pp[0], pp[1].name))


def read_sheet(path: Path) -> list[dict[str, str]]:
    """First worksheet, header in row 1; fully blank rows are skipped."""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        values: Iterator[tuple[object, ...]] = wb.worksheets[0].iter_rows(values_only=True)
        header = next(values, None)
        if header is None:
            return []
        names = [cell_to_text(h) for h in header]
        if SAMPLE_ID not in names:
            raise ValueError(f"{path.name}: no {SAMPLE_ID} column in row 1")
        rows = [
            {name: cell_to_text(v) for name, v in zip(names, raw, strict=False) if name}
            for raw in values
        ]
        return [r for r in rows if any(r.values())]
    finally:
        wb.close()


def count_sheet_edits(cells: dict[str, str], key_row: dict[str, str]) -> int:
    """Read-only cells present in both the sheet and the key that disagree."""
    return sum(
        1
        for col in READ_ONLY_COLUMNS
        if col in cells and col in key_row and cells[col].lower() != key_row[col].lower()
    )


def build_row(part: int, cells: dict[str, str], key_row: dict[str, str]) -> LabelRow:
    return LabelRow(
        sample_id=key_row[SAMPLE_ID],
        part=part,
        key={c: key_row.get(c, "") for c in (*READ_ONLY_COLUMNS, *KEY_EXTRA_COLUMNS)},
        human={c: cells.get(c, "") for c in HUMAN_COLUMNS},
        reviewer=cells.get(REVIEWER_COLUMN, ""),
    )


def pick_first(rows: Sequence[LabelRow]) -> LabelRow:
    """First labeller by part; an unlabelled row yields to a labelled one."""
    return next((r for r in rows if r.is_labelled), rows[0])


def overlap_pair(rows: Sequence[LabelRow]) -> tuple[LabelRow, LabelRow] | None:
    """The scored row and the next labeller from another part (agreement on the overlap)."""
    first = pick_first(rows)
    other = next((r for r in rows if r.part != first.part), None)
    return None if other is None else (first, other)


def load_sample(sheets_dir: Path, key_path: Path) -> LoadedSample:
    key = load_key(key_path)
    sheets = find_sheets(sheets_dir)
    if not sheets:
        raise ValueError(f"no {SHEET_GLOB} in the sheets folder")
    by_sample: dict[str, list[LabelRow]] = {}
    rows_per_part = dict.fromkeys(PARTS, 0)
    edits = not_in_key = 0
    reviewers: set[str] = set()
    for part, path in sheets:
        for cells in read_sheet(path):
            rows_per_part[part] += 1
            key_row = key.get(cells.get(SAMPLE_ID, ""))
            if key_row is None:
                not_in_key += 1
                continue
            edits += count_sheet_edits(cells, key_row)
            row = build_row(part, cells, key_row)
            if row.reviewer:
                reviewers.add(row.reviewer.lower())
            by_sample.setdefault(row.sample_id, []).append(row)
    groups = list(by_sample.values())
    pairs = [p for p in (overlap_pair(g) for g in groups) if p is not None]
    within = sum(len(g) - len({r.part for r in g}) for g in groups)
    return LoadedSample(
        rows=[pick_first(g) for g in groups],
        overlaps=pairs,
        rows_per_part=rows_per_part,
        duplicate_samples=len(pairs),
        duplicates_within_part=within,
        sheet_edit_warnings=edits,
        rows_not_in_key=not_in_key,
        reviewers=len(reviewers),
    )
