"""Write the aggregate records as `label_score.md` and `label_score.csv` (long format)."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path

from steps.s02_delay_event.labels.score import Record

CSV_NAME = "label_score.csv"
MD_NAME = "label_score.md"
CSV_COLUMNS = ("section", "group", "metric", "value", "n", "ci_low", "ci_high")

SECTION_TITLES: dict[str, str] = {
    "counts": "Counts",
    "delay_detection.llm_event_type": "Delay detection: llm_event_type",
    "delay_detection.llm_v3_event_type": "Delay detection: llm_v3_event_type",
    "extraction": "Extraction accuracy (rows with H_is_delay = Y)",
    "po_link": "PO-link accuracy (Y over Y + N)",
    "llm_overall": "LLM overall (H_llm_correct)",
    "unsure_share": 'Share of "?" per human column (labelled rows)',
    "agreement": "Inter-labeller agreement on the overlap",
}


def fmt(value: float | int | None) -> str:
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    return f"{value:.4f}"


def csv_cells(rec: Record) -> list[str]:
    return [
        rec.section,
        rec.group,
        rec.metric,
        fmt(rec.value),
        fmt(rec.n),
        fmt(rec.ci_low),
        fmt(rec.ci_high),
    ]


def write_csv(records: Sequence[Record], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(csv_cells(r) for r in records)


def md_value(rec: Record) -> str:
    if rec.value is None:
        return "–"
    return str(rec.value) if isinstance(rec.value, int) else f"{rec.value:.3f}"


def md_ci(rec: Record) -> str:
    if rec.ci_low is None or rec.ci_high is None:
        return ""
    return f"[{rec.ci_low:.3f}, {rec.ci_high:.3f}]"


def md_section(section: str, records: Sequence[Record]) -> list[str]:
    lines = [
        f"## {SECTION_TITLES.get(section, section)}",
        "",
        "| group | metric | value | n | 95 % CI |",
        "|---|---|---:|---:|---|",
    ]
    lines += [
        f"| {r.group} | {r.metric} | {md_value(r)} | {'' if r.n is None else r.n} | {md_ci(r)} |"
        for r in records
    ]
    return [*lines, ""]


def render_md(records: Sequence[Record]) -> str:
    sections = list(dict.fromkeys(r.section for r in records))
    lines = [
        "# Label score",
        "",
        "Aggregates only: no sample, email, order, item, note or reviewer appears here.",
        "CI = 95 % Wilson interval. Delay positive = llm event type in "
        "{delay_notice, new_delivery_date, partial_delivery}.",
        "",
    ]
    for section in sections:
        lines += md_section(section, [r for r in records if r.section == section])
    return "\n".join(lines)


def write_report(records: Sequence[Record], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(records, out_dir / CSV_NAME)
    md_path = out_dir / MD_NAME
    md_path.write_text(render_md(records), encoding="utf-8")
    return md_path
