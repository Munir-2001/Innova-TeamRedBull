"""Turn the loaded sample into aggregate records (long format). No row value leaves here."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from steps.s02_delay_event.labels import metrics as m
from steps.s02_delay_event.labels.read import HUMAN_COLUMNS, PARTS, LabelRow, LoadedSample

MODEL_COLUMNS: tuple[str, ...] = ("llm_event_type", "llm_v3_event_type")
LLM_VERDICTS: tuple[str, ...] = ("y", "partly", "n")
PO_LINK_VALUES = ("y", "n", "no_link")
ALL = "all"

Compare = Callable[[str, str], bool | None]
EXTRACTION_FIELDS: tuple[tuple[str, str, str, Compare], ...] = (
    ("event_type", "llm_event_type", "H_event_type", m.event_type_correct),
    ("order_number", "llm_order_numbers", "H_order_number", m.order_correct),
    ("item", "llm_items", "H_item", m.item_correct),
    ("new_date", "llm_new_date", "H_new_date", m.date_correct),
    ("quantity", "llm_lines", "H_quantity", m.quantity_correct),
)
AGREEMENT_COLUMNS: tuple[str, ...] = tuple(c for c in HUMAN_COLUMNS if c != "H_notes")


@dataclass(frozen=True)
class Record:
    section: str
    group: str
    metric: str
    value: float | int | None
    n: int | None = None
    ci_low: float | None = None
    ci_high: float | None = None


def count(section: str, group: str, metric: str, value: int) -> Record:
    return Record(section, group, metric, value)


def rate(section: str, group: str, metric: str, k: int, n: int) -> Record:
    ci = m.wilson(k, n)
    return Record(
        section,
        group,
        metric,
        m.ratio(k, n),
        n,
        None if ci is None else ci[0],
        None if ci is None else ci[1],
    )


def version_groups(rows: Sequence[LabelRow]) -> list[tuple[str, list[LabelRow]]]:
    """One group per `prompt_version` of the key (v3, v3pdf): a pilot's before / after numbers
    are read apart. No groups when the key has no version."""
    versions = sorted({r.key.get("prompt_version", "") for r in rows} - {""})
    return [
        (f"prompt_version={v}", [r for r in rows if r.key.get("prompt_version") == v])
        for v in versions
    ]


def stratum_groups(rows: Sequence[LabelRow]) -> list[tuple[str, list[LabelRow]]]:
    strata = sorted({r.key["stratum"] or "blank" for r in rows})
    by = [(f"stratum={s}", [r for r in rows if (r.key["stratum"] or "blank") == s]) for s in strata]
    return [(ALL, list(rows)), *by, *version_groups(rows)]


# --- 1. delay detection -------------------------------------------------------------


def _detection_reason(row: LabelRow, model: str) -> str:
    """'ok' or why the row is left out of the confusion matrix."""
    h = row.human["H_is_delay"].strip()
    if h == "":
        return "excluded_blank"
    if h == m.UNSURE:
        return "excluded_unsure"
    if m.yes_no(h) is None:
        return "excluded_other"
    return "excluded_no_prediction" if not row.key[model].strip() else "ok"


def detection_group(model: str, group: str, rows: Sequence[LabelRow]) -> list[Record]:
    section = f"delay_detection.{model}"
    reasons = Counter(_detection_reason(r, model) for r in rows)
    scored = [r for r in rows if _detection_reason(r, model) == "ok"]
    cm = m.confusion(
        (m.is_delay_prediction(r.key[model]), m.yes_no(r.human["H_is_delay"]) is True)
        for r in scored
    )
    return [
        count(section, group, "tp", cm.tp),
        count(section, group, "fp", cm.fp),
        count(section, group, "fn", cm.fn),
        count(section, group, "tn", cm.tn),
        rate(section, group, "precision", cm.tp, cm.tp + cm.fp),
        rate(section, group, "recall", cm.tp, cm.tp + cm.fn),
        Record(section, group, "f1", cm.f1, cm.n),
        *(
            count(section, group, reason, reasons[reason])
            for reason in (
                "excluded_unsure",
                "excluded_blank",
                "excluded_other",
                "excluded_no_prediction",
            )
        ),
    ]


def delay_detection(rows: Sequence[LabelRow]) -> list[Record]:
    return [
        rec
        for model in MODEL_COLUMNS
        for group, members in stratum_groups(rows)
        for rec in detection_group(model, group, members)
    ]


# --- 2. extraction accuracy ---------------------------------------------------------


def extraction(rows: Sequence[LabelRow]) -> list[Record]:
    delays = [r for r in rows if m.yes_no(r.human["H_is_delay"]) is True]
    out: list[Record] = []
    for suffix, members in [("", delays)] + [(f"|{g}", v) for g, v in version_groups(delays)]:
        for field, llm_col, human_col, compare in EXTRACTION_FIELDS:
            verdicts = [
                compare(r.key[llm_col], r.human[human_col])
                for r in members
                if not m.is_blank_or_unsure(r.human[human_col])
            ]
            read = [v for v in verdicts if v is not None]
            group = field + suffix
            out.append(rate("extraction", group, "accuracy", sum(read), len(read)))
            out.append(count("extraction", group, "human_unreadable", len(verdicts) - len(read)))
    return out


# --- 3. PO-link accuracy ------------------------------------------------------------


def po_link_group(group: str, rows: Sequence[LabelRow]) -> list[Record]:
    values = Counter(r.human["H_po_link_correct"].strip().lower() for r in rows)
    yes, no = values["y"], values["n"]
    other = sum(v for k, v in values.items() if k not in (*PO_LINK_VALUES, m.UNSURE, ""))
    return [
        rate("po_link", group, "accuracy", yes, yes + no),
        count("po_link", group, "no_link", values["no_link"]),
        count("po_link", group, "excluded_unsure", values[m.UNSURE]),
        count("po_link", group, "excluded_blank", values[""]),
        count("po_link", group, "excluded_other", other),
    ]


def po_link(rows: Sequence[LabelRow]) -> list[Record]:
    flags = sorted({r.key["in_delay_events"].lower() or "blank" for r in rows})
    groups = [(ALL, list(rows))] + [
        (
            f"in_delay_events={f}",
            [r for r in rows if (r.key["in_delay_events"].lower() or "blank") == f],
        )
        for f in flags
    ]
    return [rec for group, members in groups for rec in po_link_group(group, members)]


# --- 4. LLM overall, 5. share of "?" ------------------------------------------------


def llm_overall(rows: Sequence[LabelRow]) -> list[Record]:
    values = Counter(r.human["H_llm_correct"].strip().lower() for r in rows)
    n = sum(values[v] for v in LLM_VERDICTS)
    return [
        *(rate("llm_overall", ALL, f"share_{v}", values[v], n) for v in LLM_VERDICTS),
        count("llm_overall", ALL, "excluded", sum(values.values()) - n),
    ]


def unsure_share(rows: Sequence[LabelRow]) -> list[Record]:
    labelled = [r for r in rows if r.is_labelled]
    return [
        rate(
            "unsure_share",
            col,
            "share_unsure",
            sum(1 for r in labelled if r.human[col].strip() == m.UNSURE),
            len(labelled),
        )
        for col in AGREEMENT_COLUMNS
    ]


# --- 6. counts, 7. agreement --------------------------------------------------------


def counts(sample: LoadedSample) -> list[Record]:
    labelled = sum(1 for r in sample.rows if r.is_labelled)
    per_part = [count("counts", f"part{p}", "rows_read", sample.rows_per_part[p]) for p in PARTS]
    return [
        *per_part,
        count("counts", ALL, "samples_scored", len(sample.rows)),
        count("counts", ALL, "labelled", labelled),
        count("counts", ALL, "unlabelled", len(sample.rows) - labelled),
        count("counts", ALL, "duplicates_across_parts", sample.duplicate_samples),
        count("counts", ALL, "duplicates_within_part", sample.duplicates_within_part),
        count("counts", ALL, "sheet_edit_warnings", sample.sheet_edit_warnings),
        count("counts", ALL, "rows_not_in_key", sample.rows_not_in_key),
        count("counts", ALL, "reviewers", sample.reviewers),
    ]


def agreement(pairs: Sequence[tuple[LabelRow, LabelRow]]) -> list[Record]:
    yn = [
        (str(m.yes_no(a.human["H_is_delay"])), str(m.yes_no(b.human["H_is_delay"])))
        for a, b in pairs
        if m.yes_no(a.human["H_is_delay"]) is not None
        and m.yes_no(b.human["H_is_delay"]) is not None
    ]
    out = [
        count("agreement", ALL, "overlap_samples", len(pairs)),
        Record("agreement", "H_is_delay", "kappa", m.cohen_kappa(yn), len(yn)),
    ]
    for col in AGREEMENT_COLUMNS:
        both = [
            (a.human[col], b.human[col])
            for a, b in pairs
            if not m.is_blank_or_unsure(a.human[col]) and not m.is_blank_or_unsure(b.human[col])
        ]
        agree = sum(1 for x, y in both if m.human_equal(col, x, y))
        out.append(rate("agreement", col, "raw_agreement", agree, len(both)))
    return out


def score(sample: LoadedSample) -> list[Record]:
    rows = sample.rows
    return [
        *counts(sample),
        *delay_detection(rows),
        *extraction(rows),
        *po_link(rows),
        *llm_overall(rows),
        *unsure_share(rows),
        *agreement(sample.overlaps),
    ]


def find(records: Sequence[Record], section: str, group: str, metric: str) -> Record | None:
    return next(
        (r for r in records if (r.section, r.group, r.metric) == (section, group, metric)),
        None,
    )


def summary_line(records: Sequence[Record]) -> str:
    def val(section: str, group: str, metric: str) -> float | int | None:
        rec = find(records, section, group, metric)
        return None if rec is None else rec.value

    f1 = val("delay_detection.llm_event_type", ALL, "f1")
    f1_text = "n/a" if f1 is None else f"{f1:.3f}"
    return (
        f"label-score: {val('counts', ALL, 'samples_scored')} samples "
        f"({val('counts', ALL, 'labelled')} labelled), delay F1 {f1_text}, "
        f"{val('counts', ALL, 'sheet_edit_warnings')} sheet-edit warnings"
    )
