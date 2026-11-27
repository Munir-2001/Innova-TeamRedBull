"""`innova-agent link-replay` (plan S7): silver-shaped readings, emails parquet and package, all
synthetic, give exact known report numbers; the report and the summary carry no id, code or
account; a laptop refuses a package marked real; strict and silver modes both run; the fair
comparison keeps only the reference's emails; known receipts give known proxy buckets."""

import json
from datetime import UTC, date, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.cli import main
from innova_agent.nightly.link_replay import (
    REPORT_FILE,
    SUMMARY_FILE,
    compare,
    load_emails,
    load_readings,
    load_replay_config,
    receipt_proxy,
)
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import SenderConfig
from steps.shared.workdays import add_working_days

RUN = "v3_synthetic_run"
S1, S2 = "90000001", "90000002"
X, Y, Z, W = "C731107A", "C731108A", "C731109A", "C731110A"
ORDERED, ORIGINAL = date(2025, 3, 3), date(2025, 6, 5)
E_LATE, E_QUOTE, E_THREAD, E_SOLICIT, E_ORDER, E_INVOICE, E_ITEM, E_ERROR = (
    9731001,
    9731002,
    9731003,
    9731004,
    9731005,
    9731006,
    9731008,
    9731009,
)
FROM = "Fornitore <ordini@fornitore-7310.example>"
LATER_WAVE = "synthetic_later_wave"
DATES = "consegna prevista il 20/06/2025, riga due il 05/06/2025"
# every id, code and account of the fixture: none may reach the report or the summary
SECRETS = (
    *(str(e) for e in (E_LATE, E_QUOTE, E_THREAD, E_SOLICIT, E_ORDER, E_INVOICE, E_ITEM, E_ERROR)),
    "48213",
    "48214",
    "48299",
    S1,
    S2,
    X,
    Y,
    Z,
    W,
    "fornitore-7310",
    "msg-731",
)


# ---- fixture files ------------------------------------------------------------------------------
Received = dict[tuple[str, str], date]  # (n, r) -> d_received


def _po_lines(received: Received | None = None) -> pa.Table:
    got = received or {}
    rows = [
        ("48213", "1", S1, X),
        ("48213", "2", S1, Y),
        ("48214", "1", S1, Z),
        ("48299", "1", S2, W),
    ]
    return pa.table(
        {
            "a": ["2025"] * len(rows),
            "s": [""] * len(rows),
            "n": [r[0] for r in rows],
            "r": [r[1] for r in rows],
            "supplier": [r[2] for r in rows],
            "item": [r[3] for r in rows],
            "qty": [10.0] * len(rows),
            "d_order": [ORDERED] * len(rows),
            "d_original": [ORIGINAL] * len(rows),
            "d_received": pa.array([got.get((r[0], r[1])) for r in rows], pa.date32()),
            "d_due": [ORIGINAL] * len(rows),
        }
    )


def _reference() -> pa.Table:
    """Silver's delay_events, by hand: one row per outcome the report counts."""
    rows: list[dict[str, Any]] = [
        # matched, same PO line, all four columns agree
        dict(e=E_LATE, l=1, sc="line", lv="llm_order", c="high", n="48213", r="1",
             d=date(2025, 6, 20), q=10.0, sl=15),
        # matched on (email, line) but on another PO line; qty and item disagree
        dict(e=E_LATE, l=2, sc="line", lv="llm_order", c="high", n="48213", r="1",
             d=date(2025, 6, 5), q=7.0, sl=0),
        # matched, same PO line; new_date and slip disagree
        dict(e=E_THREAD, l=1, sc="line", lv="thread_link", c="high", n="48214", r="1",
             d=date(2025, 6, 21), q=10.0, sl=16),
        # order-level, matched on (email, PO line)
        dict(e=E_ORDER, l=1, sc="order", lv="order_level_rule", c="medium", n="48299", r="1",
             d=date(2025, 6, 20), q=10.0, sl=15),
        # an email with no reading: missing in ours
        dict(e=E_QUOTE, l=1, sc="line", lv="rule_link", c="high", n="48214", r="1",
             d=date(2025, 6, 20), q=10.0, sl=15),
    ]  # fmt: skip
    return pa.table(
        {
            "email_id": [str(r["e"]) for r in rows],
            "line_no": pa.array([r["l"] for r in rows], pa.int32()),
            "event_scope": [r["sc"] for r in rows],
            "match_level": [r["lv"] for r in rows],
            "match_confidence": [r["c"] for r in rows],
            "a": ["2025"] * len(rows),
            "s": [""] * len(rows),
            "n": [r["n"] for r in rows],
            "r": [r["r"] for r in rows],
            "new_date": [r["d"] for r in rows],
            "qty_used": [r["q"] for r in rows],
            "slip_days_vs_original": pa.array([r["sl"] for r in rows], pa.int64()),
            # the reference PO line's item
            "item": [{"48213": X, "48214": Z, "48299": W}[r["n"]] for r in rows],
        }
    )


def write_package(root: Path, *, synthetic: bool = True, received: Received | None = None) -> Path:
    contract = root / cs.CONTRACT_DIR
    contract.mkdir(parents=True)
    pq.write_table(_po_lines(received), contract / cs.PO_LINES.file)
    pq.write_table(
        pa.table({"ar_codart": [X, Y, Z, W], "ar_forn": [S1, S1, S1, S2], "ar_forn2": [""] * 4}),
        contract / cs.ITEM_MASTER.file,
    )
    pq.write_table(_reference(), contract / cs.DELAY_EVENTS.file)
    (contract / cs.MANIFEST).write_text(json.dumps({"synthetic": synthetic}), encoding="utf-8")
    return root


def _email(
    i: int, day: int, body: str, *, thread: str | None = None, reply_to: str | None = None
) -> dict[str, Any]:
    return {
        "i": i,
        "message_id": f"<msg-{i}@fornitore-7310.example>",
        "thread_id": thread or f"thread-{i}",
        "labels": "Inbox",
        "date": format_datetime(datetime(2025, 5, day, 9, tzinfo=UTC)),
        "from_": FROM,
        "to": "acquisti@innova.example",
        "cc": None,
        "subject": "Ordine",
        "in_reply_to": f"<msg-{reply_to}@fornitore-7310.example>" if reply_to else None,
        "n_attachments": 0,
        "attachments": None,
        "body": body,
        "size": len(body),
        "error": None,
    }


def write_emails(path: Path) -> Path:
    rows = [
        _email(E_QUOTE, 9, "Rif. ordine n. 48214 del 03/03/2025"),  # not read: thread memory
        _email(E_LATE, 10, DATES),
        # a reply in another thread: in_reply_to must become the parent's email id
        _email(E_THREAD, 11, "consegna prevista il 20/06/2025", reply_to=str(E_QUOTE)),
        _email(E_SOLICIT, 12, DATES),
        _email(E_ORDER, 13, "Rif. ordine n. 48299 del 03/03/2025\nconsegna prevista il 20/06/2025"),
        _email(E_INVOICE, 14, DATES),
        _email(E_ITEM, 15, DATES),
        _email(E_ERROR, 16, DATES),
    ]
    pq.write_table(pa.Table.from_pylist(rows), path)
    return path


_RUN_COLUMNS = (
    "run_id VARCHAR, email_id BIGINT, selection_reason VARCHAR, model VARCHAR, "
    "prompt_version VARCHAR, event_type VARCHAR, sender_role VARCHAR, affects_delivery BOOLEAN, "
    "reason_category VARCHAR, reason_summary VARCHAR, order_numbers VARCHAR, "
    "supplier_refs VARCHAR, proposed_date DATE, confidence VARCHAR, n_lines INTEGER, "
    "dates_nulled INTEGER, raw_json VARCHAR, error VARCHAR, seconds DOUBLE, "
    "processed_at TIMESTAMP, truncated BOOLEAN"
)
_LINE_COLUMNS = (
    "run_id VARCHAR, email_id BIGINT, line_no INTEGER, order_number VARCHAR, item_code VARCHAR, "
    "quantity DOUBLE, old_date DATE, new_date DATE, date_kind VARCHAR, qty_now DOUBLE, "
    "date_now DATE, qty_later DOUBLE, date_later DATE, supplier_item_code VARCHAR, unit VARCHAR"
)


def _run_row(
    run: str,
    email: int,
    event_type: str,
    error: str | None = None,
    selection: str = "change_of_plan",
) -> tuple[Any, ...]:
    return (
        run, email, selection, "synthetic-model", "v3", event_type, "supplier", True,
        "production_capacity", "synthetic", '["48213"]', "[]", None, "high", 1, 0, "{}", error,
        1.0, datetime(2026, 10, 28, 1, 0), False,
    )  # fmt: skip


def _line_row(
    run: str, email: int, line_no: int, order: str | None, item: str | None, new_date: date
) -> tuple[Any, ...]:
    return (
        run, email, line_no, order, item, 10.0, None, new_date, "arrival", None, None, None,
        None, None, "pz",
    )  # fmt: skip


def write_readings(path: Path) -> Path:
    june20, june5 = date(2025, 6, 20), date(2025, 6, 5)
    runs = [
        _run_row(RUN, E_LATE, "new_delivery_date"),
        _run_row(RUN, E_THREAD, "delay_notice"),
        _run_row(RUN, E_SOLICIT, "solicitation"),
        _run_row(RUN, E_ORDER, "new_delivery_date"),
        _run_row(RUN, E_INVOICE, "invoice_admin"),
        # read in a later wave: the reference has no row for this email
        _run_row(RUN, E_ITEM, "order_confirmation", selection=LATER_WAVE),
        _run_row(RUN, E_ERROR, "new_delivery_date", error="timeout"),  # not read
        _run_row("other_run", E_QUOTE, "new_delivery_date"),  # another run: ignored
    ]
    lines = [
        _line_row(RUN, E_LATE, 1, "48213", X, june20),
        _line_row(RUN, E_LATE, 2, "48213", Y, june5),
        _line_row(RUN, E_THREAD, 1, None, Z, june20),
        _line_row(RUN, E_SOLICIT, 1, "48213", X, june20),
        _line_row(RUN, E_ORDER, 1, None, None, june20),
        _line_row(RUN, E_INVOICE, 1, "48213", X, june20),
        _line_row(RUN, E_ITEM, 1, None, Y, june5),
        _line_row(RUN, E_ERROR, 1, "48213", X, june20),
        _line_row("other_run", E_QUOTE, 1, "48214", Z, june20),
    ]
    with duckdb.connect(str(path)) as con:
        con.execute(f"CREATE TABLE llm_v3_runs ({_RUN_COLUMNS})")
        con.execute(f"CREATE TABLE llm_v3_lines ({_LINE_COLUMNS})")
        con.executemany(f"INSERT INTO llm_v3_runs VALUES ({', '.join('?' * 21)})", runs)
        con.executemany(f"INSERT INTO llm_v3_lines VALUES ({', '.join('?' * 15)})", lines)
    return path


# the known numbers below follow silver's rule that a solicitation is never an event; the app's
# default keeps a supplier's dated one (25 Nov), measured apart in test_supplier_solicitation_kept
CONFIG = (
    "extract:\n  own_domains: [innova.example]\n"
    "  linking:\n    keep_supplier_dated_solicitation: false\n"
)
DEFAULT_CONFIG = "extract:\n  own_domains: [innova.example]\n"


@pytest.fixture
def inputs(tmp_path: Path) -> dict[str, Path]:
    config = tmp_path / "nightly.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    return {
        "readings": write_readings(tmp_path / "email_llm_v3.duckdb"),
        "emails": write_emails(tmp_path / "emails.parquet"),
        "package": write_package(tmp_path / "data"),
        "config": config,
    }


def _replay(inputs: dict[str, Path], out: Path, mode: str = "strict") -> int:
    return main(
        [
            "link-replay",
            "--readings", str(inputs["readings"]),
            "--run-id", RUN,
            "--emails", str(inputs["emails"]),
            "--package", str(inputs["package"]),
            "--config", str(inputs["config"]),
            "--mode", mode,
            "--out", str(out),
        ]
    )  # fmt: skip


def _summary(out: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((out / SUMMARY_FILE).read_text("utf-8"))
    return loaded


# ---- known numbers ------------------------------------------------------------------------------
def test_report_numbers(inputs: dict[str, Path], tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert _replay(inputs, out) == 0
    s = _summary(out)
    assert s["mode"] == "strict" and s["run_id"] == RUN
    assert s["totals"] == {
        "emails": 8,
        "emails_read": 6,  # the error run is not read
        "lines": 7,
        "our_events": 5,
        "reference_events": 5,
    }
    assert s["inputs"]["readings"] == 6
    assert s["inputs"]["readings_error_runs"] == 1
    assert s["inputs"]["replies_resolved"] == 1
    assert s["by_reference_level"] == {
        "llm_order": {
            "reference": 2,
            "ours_same_key": 2,
            "same_po_line": 1,
            "other_po_line": 1,
            "missing_in_ours": 0,
            "other_scope_same_po_line": 0,
        },
        "order_level_rule": {
            "reference": 1,
            "ours_same_key": 1,
            "same_po_line": 1,
            "other_po_line": 0,
            "missing_in_ours": 0,
            "other_scope_same_po_line": 0,
        },
        "rule_link": {
            "reference": 1,
            "ours_same_key": 0,
            "same_po_line": 0,
            "other_po_line": 0,
            "missing_in_ours": 1,
            "other_scope_same_po_line": 0,
        },
        "thread_link": {
            "reference": 1,
            "ours_same_key": 1,
            "same_po_line": 1,
            "other_po_line": 0,
            "missing_in_ours": 0,
            "other_scope_same_po_line": 0,
        },
    }
    assert s["ours_only_by_level"] == {"supplier_item_qty": 1}
    assert s["confidence_scope"] == {
        "reference": {"high": {"line": 4}, "medium": {"order": 1}},
        "ours": {"high": {"line": 4}, "medium": {"order": 1}},
    }
    assert s["agreement"] == {
        "joined": 4,
        "new_date": 3,
        "qty_used": 3,
        "slip_days_vs_original": 3,
        "item": 3,  # E_LATE line 2 sits on another PO line, with another item
    }
    assert s["excluded"] == {"solicitation": 1, "unknown_type": 1}
    assert s["builder_counts"]["events"] == 5
    # the reply resolved to its parent's email id, so the parent's quoted order is inherited
    assert s["builder_counts"]["match_level:thread_link"] == 1
    assert s["planner_groups"] == {"late": 3, "confirmed": 2, "open_question": 0}
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "# Link replay" in report and "not the full announced arrival" in report


def test_supplier_solicitation_kept(inputs: dict[str, Path], tmp_path: Path) -> None:
    # default linking: E_SOLICIT (a supplier, dates written in the email) is a promise
    inputs["config"].write_text(DEFAULT_CONFIG, encoding="utf-8")
    out = tmp_path / "out"
    assert _replay(inputs, out) == 0
    s = _summary(out)
    assert s["totals"]["our_events"] == 6 and s["totals"]["reference_events"] == 5
    assert s["excluded"] == {"solicitation": 0, "unknown_type": 1}
    assert s["builder_counts"]["solicitation_kept"] == 1


def test_stored_line_numbers_reach_the_builder(tmp_path: Path) -> None:
    """A reading stored as lines [1, 3] keeps those numbers, so its event keys match the export."""
    path = tmp_path / "gaps.duckdb"
    june20 = date(2025, 6, 20)
    with duckdb.connect(str(path)) as con:
        con.execute(f"CREATE TABLE llm_v3_runs ({_RUN_COLUMNS})")
        con.execute(f"CREATE TABLE llm_v3_lines ({_LINE_COLUMNS})")
        con.execute(
            f"INSERT INTO llm_v3_runs VALUES ({', '.join('?' * 21)})",
            _run_row(RUN, E_LATE, "new_delivery_date"),
        )
        con.executemany(
            f"INSERT INTO llm_v3_lines VALUES ({', '.join('?' * 15)})",
            [_line_row(RUN, E_LATE, n, "48213", X, june20) for n in (3, 1)],
        )
    readings = load_readings(path, RUN)
    emails, _ = load_emails(
        write_emails(tmp_path / "emails.parquet"),
        SenderConfig(),
        readings.by_email,
        readings.line_nos,
    )
    by_id = {e.email_id: e.line_nos for e in emails}
    assert by_id[str(E_LATE)] == (1, 3)
    assert by_id[str(E_QUOTE)] is None  # not read: no line numbers


def test_report_has_no_ids(inputs: dict[str, Path], tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert _replay(inputs, out) == 0
    for name in (REPORT_FILE, SUMMARY_FILE):
        text = (out / name).read_text("utf-8")
        leaked = [secret for secret in SECRETS if secret in text]
        assert leaked == [], name


def test_laptop_refuses_real(
    inputs: dict[str, Path], tmp_path: Path, laptop: None, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = inputs["package"] / cs.CONTRACT_DIR / cs.MANIFEST
    manifest.write_text(json.dumps({"synthetic": False}), encoding="utf-8")
    out = tmp_path / "out"
    assert _replay(inputs, out) == 2
    assert "MACHINE=laptop" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("mode", ["strict", "silver"])
def test_strict_and_silver_both_run(inputs: dict[str, Path], tmp_path: Path, mode: str) -> None:
    out = tmp_path / mode
    assert _replay(inputs, out, mode) == 0
    s = _summary(out)
    assert s["mode"] == mode
    assert s["totals"]["reference_events"] == 5
    assert (out / REPORT_FILE).read_text("utf-8").startswith("# Link replay")


def test_out_inside_package_refused(inputs: dict[str, Path]) -> None:
    assert _replay(inputs, inputs["package"] / "replay") == 1


def test_minimal_config_refuses_unknown_keys(tmp_path: Path) -> None:
    config = tmp_path / "bad.yaml"
    config.write_text("extract:\n  own_domain: [x.example]\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="own_domain"):
        load_replay_config(config)


# ---- fair comparison: only the reference's emails ----------------------------------------------
def test_fair_comparison_drops_emails_outside_reference(
    inputs: dict[str, Path], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    assert _replay(inputs, out) == 0
    s = _summary(out)
    fair = s["on_reference_emails"]
    # E_LATE, E_THREAD, E_ORDER, E_QUOTE; E_ITEM (read later) is not in the reference
    assert fair["reference_emails"] == 4
    assert fair["our_events_on_reference_emails"] == 4
    assert fair["our_events_on_other_emails"] == 1
    # the full comparison counts E_ITEM's event as ours-only; the fair one does not
    assert s["ours_only_by_level"] == {"supplier_item_qty": 1}
    assert fair["ours_only_by_level"] == {}
    assert fair["by_reference_level"] == s["by_reference_level"]
    assert fair["confidence_scope"]["ours"] == {"high": {"line": 3}, "medium": {"order": 1}}
    assert fair["agreement"] == s["agreement"]
    # the breakdown takes the reasons from the readings, whatever they are named
    assert fair["ours_only_by_selection_reason"] == {
        LATER_WAVE: {"reference_emails": 0, "other_emails": 1}
    }
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "## Fair comparison" in report and LATER_WAVE in report


def test_fair_comparison_without_selection_reason(inputs: dict[str, Path], tmp_path: Path) -> None:
    with duckdb.connect(str(inputs["readings"])) as con:
        con.execute("ALTER TABLE llm_v3_runs DROP COLUMN selection_reason")
    out = tmp_path / "out"
    assert _replay(inputs, out) == 0
    fair = _summary(out)["on_reference_emails"]
    assert "ours_only_by_selection_reason" not in fair
    assert fair["ours_only_by_level"] == {}
    assert "selection_reason" not in (out / REPORT_FILE).read_text("utf-8")


# ---- truth proxy from ERP receipts -------------------------------------------------------------
# 48213/1 one working day after June 20, late; 48213/2 on the promise, on time; 48214/1 ten
# working days after June 20, late; 48299/1 not received.
RECEIVED: Received = {
    ("48213", "1"): date(2025, 6, 23),
    ("48213", "2"): ORIGINAL,
    ("48214", "1"): date(2025, 7, 4),
}
_BUCKET = {"le3": "<=3", "b4_10": "4-10", "b11_30": "11-30", "gt30": ">30"}


def _stats(
    events: int, received: int, late: int, share: float | None, **gaps: int
) -> dict[str, Any]:
    buckets = {"<=3": 0, "4-10": 0, "11-30": 0, ">30": 0, "no_new_date": 0}
    buckets.update({_BUCKET[k]: v for k, v in gaps.items()})
    return {
        "events": events,
        "received": received,
        "received_late": late,
        "late_share": share,
        "gap_workdays": buckets,
    }


def test_receipt_proxy_numbers(inputs: dict[str, Path], tmp_path: Path) -> None:
    package = write_package(tmp_path / "received", received=RECEIVED)
    out = tmp_path / "out"
    assert _replay({**inputs, "package": package}, out) == 0
    s = _summary(out)
    # receipts after the emails change nothing in the linking
    assert s["totals"]["our_events"] == 5
    assert s["ours_only_by_level"] == {"supplier_item_qty": 1}
    proxy = s["receipt_proxy"]
    assert proxy["ours"] == {
        "llm_order": {"high": _stats(2, 2, 1, 0.5, le3=2)},
        "order_level_rule": {"medium": _stats(1, 0, 0, None)},
        "supplier_item_qty": {"high": _stats(1, 1, 0, 0.0, le3=1)},
        "thread_link": {"high": _stats(1, 1, 1, 1.0, b4_10=1)},
    }
    assert proxy["reference"] == {
        # line 2 says June 5 on 48213/1, received June 23: 12 working days
        "llm_order": {"high": _stats(2, 2, 2, 1.0, le3=1, b11_30=1)},
        "order_level_rule": {"medium": _stats(1, 0, 0, None)},
        "rule_link": {"high": _stats(1, 1, 1, 1.0, b4_10=1)},
        "thread_link": {"high": _stats(1, 1, 1, 1.0, b4_10=1)},
    }
    # E_LATE line 2: ours (48213/2, received on June 5) beats the reference's 48213/1
    assert proxy["other_po_line_closer"] == {"ours": 1, "reference": 0, "tie": 0, "no_receipt": 0}
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "## Truth proxy from ERP receipts" in report and "50.0%" in report


def test_receipt_report_has_no_ids_or_dates(inputs: dict[str, Path], tmp_path: Path) -> None:
    package = write_package(tmp_path / "received", received=RECEIVED)
    out = tmp_path / "out"
    assert _replay({**inputs, "package": package}, out) == 0
    secrets = (*SECRETS, "2025-0", "/06/2025", "/07/2025")
    for name in (REPORT_FILE, SUMMARY_FILE):
        text = (out / name).read_text("utf-8")
        assert [s for s in secrets if s in text] == [], name


ANNOUNCED = date(2025, 9, 15)  # a Monday; -30 crosses 15 Aug, which both sides skip alike


def _event(n: str, new_date: date | None) -> dict[str, Any]:
    return {
        "email_id": "1",
        "line_no": 1,
        "event_scope": "line",
        "match_level": "llm_order",
        "match_confidence": "high",
        "a": "2025",
        "s": "",
        "n": n,
        "r": "1",
        "new_date": new_date,
    }


def _receipt(gap: int | None) -> tuple[date | None, date | None]:
    """Received `gap` working days after ANNOUNCED (None: not received); promised ANNOUNCED."""
    return (None if gap is None else add_working_days(ANNOUNCED, gap), ANNOUNCED)


@pytest.mark.parametrize(
    ("ours_gap", "ref_gap", "expected"),
    [
        (0, 5, "ours"),
        (-2, 1, "reference"),  # the gap is absolute: early counts as far as late
        (4, -4, "tie"),
        (None, 3, "no_receipt"),
        (3, None, "no_receipt"),
        (None, None, "no_receipt"),
    ],
)
def test_other_po_line_closer(ours_gap: int | None, ref_gap: int | None, expected: str) -> None:
    receipts = {
        ("2025", "", "1", "1"): _receipt(ours_gap),
        ("2025", "", "2", "1"): _receipt(ref_gap),
    }
    proxy = receipt_proxy([_event("1", ANNOUNCED)], [_event("2", ANNOUNCED)], receipts)
    assert proxy["other_po_line_closer"] == {
        k: int(k == expected) for k in ("ours", "reference", "tie", "no_receipt")
    }


@pytest.mark.parametrize(
    ("gap", "bucket", "late"),
    [
        (0, "<=3", 0),
        (3, "<=3", 1),
        (-3, "<=3", 0),
        (4, "4-10", 1),
        (10, "4-10", 1),
        (11, "11-30", 1),
        (-30, "11-30", 0),
        (31, ">30", 1),
    ],
)
def test_receipt_gap_buckets(gap: int, bucket: str, late: int) -> None:
    receipts = {("2025", "", "1", "1"): _receipt(gap)}
    stats = receipt_proxy([_event("1", ANNOUNCED)], [], receipts)["ours"]["llm_order"]["high"]
    assert stats["received"] == 1 and stats["received_late"] == late
    assert stats["gap_workdays"][bucket] == 1
    assert sum(stats["gap_workdays"].values()) == 1


def test_receipt_without_new_date() -> None:
    receipts = {("2025", "", "1", "1"): _receipt(0)}
    stats = receipt_proxy([_event("1", None)], [], receipts)["ours"]["llm_order"]["high"]
    assert stats["received"] == 1 and stats["gap_workdays"]["no_new_date"] == 1


@pytest.mark.parametrize(
    ("ours", "reference", "equal"),
    [
        (X, X, 1),
        (" " + X.lower() + " ", X, 1),  # codes compare on upper(trim())
        (X, Y, 0),
        (None, X, 0),
    ],
    ids=["same", "case_and_spaces", "other_item", "no_item"],
)
def test_item_agreement(ours: str | None, reference: str, equal: int) -> None:
    def row(item: str | None) -> dict[str, Any]:
        return {
            "email_id": "e1", "line_no": 1, "event_scope": "line", "match_level": "llm_order",
            "match_confidence": "high", "a": "2025", "s": "", "n": "48213", "r": "1",
            "new_date": date(2025, 6, 20), "qty_used": 10.0, "slip_days_vs_original": 15,
            "item": item,
        }  # fmt: skip

    agreement = compare([row(ours)], [row(reference)])["agreement"]
    assert agreement == {
        "joined": 1, "new_date": 1, "qty_used": 1, "slip_days_vs_original": 1, "item": equal
    }  # fmt: skip
