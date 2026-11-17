"""label-score (#21): metrics, normalisation, sheet loading and the CLI, on synthetic sheets."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from innova_agent import cli
from steps.s02_delay_event.labels import metrics as m
from steps.s02_delay_event.labels.read import (
    HUMAN_COLUMNS,
    READ_ONLY_COLUMNS,
    LabelRow,
    LoadedSample,
    load_sample,
)
from steps.s02_delay_event.labels.score import Record, find, score
from tests.fixtures_labels import SECRET_STRINGS, build_labelling_set, mark_synthetic

# --- metrics -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pairs", "expected", "precision", "recall", "f1"),
    [
        (
            [(True, True)] * 3 + [(True, False)] + [(False, True)] * 2 + [(False, False)] * 4,
            m.Confusion(tp=3, fp=1, fn=2, tn=4),
            0.75,
            0.6,
            2 * 0.75 * 0.6 / 1.35,
        ),
        ([(False, False)] * 2, m.Confusion(tn=2), None, None, None),
        ([(True, False)], m.Confusion(fp=1), 0.0, None, None),
        ([(True, True)], m.Confusion(tp=1), 1.0, 1.0, 1.0),
    ],
)
def test_confusion_and_prf(
    pairs: list[tuple[bool, bool]],
    expected: m.Confusion,
    precision: float | None,
    recall: float | None,
    f1: float | None,
) -> None:
    cm = m.confusion(pairs)
    assert cm == expected
    assert cm.precision == pytest.approx(precision)
    assert cm.recall == pytest.approx(recall)
    assert cm.f1 == pytest.approx(f1)


@pytest.mark.parametrize(
    ("k", "n", "low", "high"),
    [(8, 10, 0.490, 0.943), (0, 10, 0.0, 0.278), (10, 10, 0.722, 1.0), (1, 2, 0.095, 0.905)],
)
def test_wilson_known_values(k: int, n: int, low: float, high: float) -> None:
    ci = m.wilson(k, n)
    assert ci is not None
    assert round(ci[0], 3) == pytest.approx(low)
    assert round(ci[1], 3) == pytest.approx(high)


def test_wilson_empty_is_none() -> None:
    assert m.wilson(0, 0) is None


@pytest.mark.parametrize(
    ("pairs", "expected"),
    [
        # 4 Y/Y, 3 N/N, 2 Y/N, 1 N/Y: po = 0.7, pe = 0.6*0.5 + 0.4*0.5 = 0.5 → 0.4
        ([("Y", "Y")] * 4 + [("N", "N")] * 3 + [("Y", "N")] * 2 + [("N", "Y")], 0.4),
        ([("Y", "Y"), ("N", "N")], 1.0),
        ([("Y", "N"), ("N", "Y")], -1.0),
        ([("Y", "Y"), ("Y", "Y")], None),  # chance agreement 1: undefined
        ([], None),
    ],
)
def test_cohen_kappa(pairs: list[tuple[str, str]], expected: float | None) -> None:
    assert m.cohen_kappa(pairs) == pytest.approx(expected)


# --- field normalisation --------------------------------------------------------------


@pytest.mark.parametrize(
    ("llm", "human", "expected"),
    [
        ("PO-000123", "po-123", True),
        ("PO-000123; PO-000124", "PO-124", True),
        ("PO-1, PO-2 | PO-3", "PO-3", True),
        ('["0045", "77"]', "45", True),
        ("PO 900", "PO 900", True),
        ("PO 900", " po900 ", True),
        ("O202600001234 /01", "O202600001234/1", True),
        ("PO-1|PO-2", "PO-3", False),
        ("", "PO-3", False),
    ],
)
def test_order_number_compare(llm: str, human: str, expected: bool) -> None:
    assert m.order_correct(llm, human) is expected


@pytest.mark.parametrize(
    ("llm", "human", "expected"),
    [
        ("ITEM-A1, ITEM-B2", " item-b2", True),
        ('["ITEM-A1"]', "ITEM-A1", True),
        ("ITEM-A1", "ITEM-A2", False),
    ],
)
def test_item_compare(llm: str, human: str, expected: bool) -> None:
    assert m.item_correct(llm, human) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-03-10", date(2026, 3, 10)),
        ("2026-03-10 00:00:00", date(2026, 3, 10)),
        ("10/03/2026", date(2026, 3, 10)),
        ("10.03.2026", date(2026, 3, 10)),
        (str((date(2026, 3, 10) - date(1899, 12, 30)).days), date(2026, 3, 10)),
        ("20260310", date(2026, 3, 10)),
        ("next week", None),
        ("", None),
        ("123", None),
    ],
)
def test_parse_date(text: str, expected: date | None) -> None:
    assert m.parse_date(text) == expected


def test_date_compare_unreadable_human_is_none() -> None:
    assert m.date_correct("2026-03-10", "soon") is None
    assert m.date_correct("2026-03-10", "10/03/2026") is True
    assert m.date_correct("2026-03-11", "10/03/2026") is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.234,5", 1234.5),
        ("1,234.5", 1234.5),
        ("12,5", 12.5),
        ("1234.5", 1234.5),
        ("1.234.567", 1234567.0),
        (" 500 ", 500.0),
        ("abc", None),
        ("", None),
    ],
)
def test_parse_number(text: str, expected: float | None) -> None:
    assert m.parse_number(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("llm", "human", "expected"),
    [
        ('[{"line": 1, "qty": 1234.5}, {"line": 2, "qty": 10}]', "1.234,5", True),
        ('[{"line": 1, "qty": 1234.5}]', "1", False),  # the line number is not a quantity
        ('{"lines": [{"quantity": "12,5"}]}', "12.5", True),
        ("[3, 7]", "7", True),  # JSON without qty keys: every number
        ("500 pcs by 2026-03-10", "500", True),
        ("100", "99", False),
        ("", "5", False),
    ],
)
def test_quantity_compare(llm: str, human: str, expected: bool) -> None:
    assert m.quantity_correct(llm, human) is expected


def test_quantity_unreadable_human_is_none() -> None:
    assert m.quantity_correct("5", "a few") is None


# --- scoring on hand-built rows ------------------------------------------------------


def _row(sid: str, stratum: str, llm: str, is_delay: str, part: int = 1) -> LabelRow:
    key = {
        **dict.fromkeys(READ_ONLY_COLUMNS, ""),
        "sample_id": sid,
        "stratum": stratum,
        "llm_event_type": llm,
    }
    human = {**dict.fromkeys(HUMAN_COLUMNS, ""), "H_is_delay": is_delay}
    return LabelRow(sid, part, key, human, "r")


def _sample(rows: list[LabelRow]) -> LoadedSample:
    return LoadedSample(rows, [], {1: len(rows), 2: 0, 3: 0, 4: 0}, 0, 0, 0, 0, 1)


def _value(records: list[Record], section: str, group: str, metric: str) -> float | int | None:
    rec = find(records, section, group, metric)
    assert rec is not None, (section, group, metric)
    return rec.value


def test_unsure_and_blank_excluded_and_counted() -> None:
    rows = [
        _row("X1", "A", "delay_notice", "Y"),
        _row("X2", "A", "delay_notice", "?"),
        _row("X3", "B", "other", ""),
        _row("X4", "B", "other", "maybe"),
        _row("X5", "B", "other", "N"),
    ]
    recs = score(_sample(rows))
    sec = "delay_detection.llm_event_type"
    assert _value(recs, sec, "all", "tp") == 1
    assert _value(recs, sec, "all", "tn") == 1
    assert _value(recs, sec, "all", "excluded_unsure") == 1
    assert _value(recs, sec, "all", "excluded_blank") == 1
    assert _value(recs, sec, "all", "excluded_other") == 1
    # v3 has no prediction on any row: all Y/N rows are excluded, none scored
    assert _value(recs, "delay_detection.llm_v3_event_type", "all", "excluded_no_prediction") == 2
    assert _value(recs, "delay_detection.llm_v3_event_type", "all", "precision") is None


def test_scores_are_split_by_prompt_version() -> None:
    """A pilot's v3 and v3pdf readings are read apart, never only mixed."""
    rows = [
        _row("X1", "A", "delay_notice", "Y"),
        _row("X2", "A", "other", "Y"),
        _row("X3", "A", "delay_notice", "Y"),
    ]
    rows = [
        LabelRow(r.sample_id, r.part, {**r.key, "prompt_version": v}, r.human, r.reviewer)
        for r, v in zip(rows, ("v3", "v3", "v3pdf"), strict=True)
    ]
    recs = score(_sample(rows))
    sec = "delay_detection.llm_event_type"
    assert _value(recs, sec, "all", "recall") == pytest.approx(2 / 3)
    assert _value(recs, sec, "prompt_version=v3", "recall") == pytest.approx(1 / 2)
    assert _value(recs, sec, "prompt_version=v3pdf", "recall") == 1
    assert find(recs, "extraction", "new_date|prompt_version=v3pdf", "accuracy") is not None
    assert find(score(_sample(rows[:0])), sec, "prompt_version=v3", "recall") is None


# --- end to end on the synthetic sheets ---------------------------------------------


@pytest.fixture
def scored(tmp_path: Path) -> tuple[LoadedSample, list[Record]]:
    sheets, key = build_labelling_set(tmp_path)
    sample = load_sample(sheets, key)
    return sample, score(sample)


def test_counts(scored: tuple[LoadedSample, list[Record]]) -> None:
    sample, recs = scored
    assert sample.rows_per_part == {1: 5, 2: 6, 3: 2, 4: 2}
    expected = {
        "samples_scored": 12,
        "labelled": 11,
        "unlabelled": 1,
        "duplicates_across_parts": 3,
        "duplicates_within_part": 0,
        "sheet_edit_warnings": 1,
        "rows_not_in_key": 0,
        "reviewers": 4,
    }
    for metric, value in expected.items():
        assert _value(recs, "counts", "all", metric) == value, metric


@pytest.mark.parametrize(
    ("section", "group", "tp", "fp", "fn", "tn"),
    [
        ("delay_detection.llm_event_type", "all", 5, 1, 1, 3),
        ("delay_detection.llm_event_type", "stratum=A", 3, 1, 1, 0),
        ("delay_detection.llm_event_type", "stratum=B", 2, 0, 0, 3),
        ("delay_detection.llm_v3_event_type", "all", 5, 1, 1, 3),
        ("delay_detection.llm_v3_event_type", "stratum=A", 3, 1, 1, 0),
    ],
)
def test_delay_detection(
    scored: tuple[LoadedSample, list[Record]],
    section: str,
    group: str,
    tp: int,
    fp: int,
    fn: int,
    tn: int,
) -> None:
    # S010 is Y in part 1 and N in part 3: first labeller wins → TP.
    # S012's llm_event_type was edited in the sheet; the key ("other") wins → TN.
    _, recs = scored
    got = tuple(_value(recs, section, group, k) for k in ("tp", "fp", "fn", "tn"))
    assert got == (tp, fp, fn, tn)


def test_delay_detection_rates_and_exclusions(scored: tuple[LoadedSample, list[Record]]) -> None:
    _, recs = scored
    sec = "delay_detection.llm_event_type"
    precision = find(recs, sec, "all", "precision")
    assert precision is not None
    assert precision.value == pytest.approx(5 / 6)
    assert precision.n == 6
    ci = m.wilson(5, 6)
    assert ci is not None
    assert (precision.ci_low, precision.ci_high) == pytest.approx(ci)
    assert _value(recs, sec, "all", "f1") == pytest.approx(5 / 6)
    assert _value(recs, sec, "all", "excluded_unsure") == 1
    assert _value(recs, sec, "all", "excluded_blank") == 1


@pytest.mark.parametrize(
    ("field", "accuracy", "n"),
    [
        ("event_type", 2 / 4, 4),
        ("order_number", 3 / 4, 4),
        ("item", 1 / 2, 2),
        ("new_date", 3 / 4, 4),
        ("quantity", 3 / 4, 4),
    ],
)
def test_extraction_accuracy(
    scored: tuple[LoadedSample, list[Record]], field: str, accuracy: float, n: int
) -> None:
    _, recs = scored
    rec = find(recs, "extraction", field, "accuracy")
    assert rec is not None
    assert rec.value == pytest.approx(accuracy)
    assert rec.n == n


@pytest.mark.parametrize(
    ("group", "accuracy", "n"),
    [("all", 5 / 7, 7), ("in_delay_events=true", 3 / 4, 4), ("in_delay_events=false", 2 / 3, 3)],
)
def test_po_link(
    scored: tuple[LoadedSample, list[Record]], group: str, accuracy: float, n: int
) -> None:
    _, recs = scored
    rec = find(recs, "po_link", group, "accuracy")
    assert rec is not None
    assert rec.value == pytest.approx(accuracy)
    assert rec.n == n


def test_po_link_side_counts(scored: tuple[LoadedSample, list[Record]]) -> None:
    _, recs = scored
    assert _value(recs, "po_link", "all", "no_link") == 1
    assert _value(recs, "po_link", "all", "excluded_unsure") == 1
    assert _value(recs, "po_link", "all", "excluded_blank") == 3


def test_llm_overall_and_unsure_share(scored: tuple[LoadedSample, list[Record]]) -> None:
    _, recs = scored
    assert _value(recs, "llm_overall", "all", "share_y") == pytest.approx(6 / 10)
    assert _value(recs, "llm_overall", "all", "share_partly") == pytest.approx(2 / 10)
    assert _value(recs, "llm_overall", "all", "share_n") == pytest.approx(2 / 10)
    assert _value(recs, "llm_overall", "all", "excluded") == 2
    assert _value(recs, "unsure_share", "H_is_delay", "share_unsure") == pytest.approx(1 / 11)
    assert _value(recs, "unsure_share", "H_item", "share_unsure") == 0


def test_overlap_agreement(scored: tuple[LoadedSample, list[Record]]) -> None:
    sample, recs = scored
    assert len(sample.overlaps) == 3
    assert all(a.part < b.part for a, b in sample.overlaps)
    assert _value(recs, "agreement", "all", "overlap_samples") == 3
    # pairs (N,N), (Y,N), (Y,Y): po = 2/3, pe = 4/9 → kappa = 0.4
    assert _value(recs, "agreement", "H_is_delay", "kappa") == pytest.approx(0.4)
    assert _value(recs, "agreement", "H_is_delay", "raw_agreement") == pytest.approx(2 / 3)
    assert _value(recs, "agreement", "H_po_link_correct", "raw_agreement") == pytest.approx(2 / 3)
    assert _value(recs, "agreement", "H_llm_correct", "raw_agreement") is None


def test_sample_not_in_key_is_counted_not_scored(tmp_path: Path) -> None:
    sheets, key = build_labelling_set(tmp_path)
    lines = key.read_text(encoding="utf-8").splitlines()
    key.write_text("\n".join(line for line in lines if not line.startswith("S009")) + "\n")
    sample = load_sample(sheets, key)
    assert sample.rows_not_in_key == 1
    assert len(sample.rows) == 11


# --- CLI ------------------------------------------------------------------------------


def test_cli_writes_aggregates_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sheets, key = build_labelling_set(tmp_path)
    out = tmp_path / "out"
    code = cli.main(["label-score", "--dir", str(sheets), "--key", str(key), "--out", str(out)])
    assert code == 0
    md = (out / "label_score.md").read_text(encoding="utf-8")
    csv_text = (out / "label_score.csv").read_text(encoding="utf-8")
    printed = capsys.readouterr().out
    assert printed.splitlines()[0] == str(out / "label_score.md")
    assert len(printed.splitlines()) == 2
    for text in (md, csv_text, printed):
        for secret in SECRET_STRINGS:
            assert secret not in text, secret
    with (out / "label_score.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0]) == ["section", "group", "metric", "value", "n", "ci_low", "ci_high"]
    sections = {r["section"] for r in rows}
    assert {
        "counts",
        "delay_detection.llm_event_type",
        "delay_detection.llm_v3_event_type",
        "extraction",
        "po_link",
        "llm_overall",
        "unsure_share",
        "agreement",
    } <= sections
    assert "## Delay detection: llm_event_type" in md


@pytest.mark.parametrize("inside", ["", "results", "results/deeper"])
def test_cli_refuses_out_inside_dir(
    tmp_path: Path, inside: str, capsys: pytest.CaptureFixture[str]
) -> None:
    sheets, key = build_labelling_set(tmp_path)
    out = sheets / inside if inside else sheets
    code = cli.main(["label-score", "--dir", str(sheets), "--key", str(key), "--out", str(out)])
    assert code == 2
    assert "outside --dir" in capsys.readouterr().err
    assert not (out / "label_score.md").exists()


def test_cli_no_sheets(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    mark_synthetic(empty)
    _, key = build_labelling_set(tmp_path / "set")
    code = cli.main(
        ["label-score", "--dir", str(empty), "--key", str(key), "--out", str(tmp_path / "o")]
    )
    assert code == 2
    assert "labelling_part" in capsys.readouterr().err


def test_cli_missing_key(tmp_path: Path) -> None:
    sheets, _ = build_labelling_set(tmp_path)
    code = cli.main(
        ["label-score", "--dir", str(sheets), "--key", str(tmp_path / "nope.csv"), "--out", "x"]
    )
    assert code == 2
