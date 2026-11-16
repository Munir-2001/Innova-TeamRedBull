"""`innova-agent link-replay` (plan S7): silver-shaped readings, emails parquet and package, all
synthetic, give exact known report numbers; the report and the summary carry no id, code or
account; a laptop refuses a package marked real; strict and silver modes both run."""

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
from innova_agent.nightly.link_replay import REPORT_FILE, SUMMARY_FILE, load_replay_config
from steps.shared.contract import schema as cs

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
def _po_lines() -> pa.Table:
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
            "d_received": pa.array([None] * len(rows), pa.date32()),
            "d_due": [ORIGINAL] * len(rows),
        }
    )


def _reference() -> pa.Table:
    """Silver's delay_events, by hand: one row per outcome the report counts."""
    rows: list[dict[str, Any]] = [
        # matched, same PO line, all three columns agree
        dict(e=E_LATE, l=1, sc="line", lv="llm_order", c="high", n="48213", r="1",
             d=date(2025, 6, 20), q=10.0, sl=15),
        # matched on (email, line) but on another PO line; qty disagrees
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
        }
    )


def write_package(root: Path, *, synthetic: bool = True) -> Path:
    contract = root / cs.CONTRACT_DIR
    contract.mkdir(parents=True)
    pq.write_table(_po_lines(), contract / cs.PO_LINES.file)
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


def _run_row(run: str, email: int, event_type: str, error: str | None = None) -> tuple[Any, ...]:
    return (
        run, email, "change_of_plan", "synthetic-model", "v3", event_type, "supplier", True,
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
        _run_row(RUN, E_ITEM, "order_confirmation"),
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


CONFIG = "extract:\n  own_domains: [innova.example]\n"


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
    }
    assert s["excluded"] == {"solicitation": 1, "unknown_type": 1}
    assert s["builder_counts"]["events"] == 5
    # the reply resolved to its parent's email id, so the parent's quoted order is inherited
    assert s["builder_counts"]["match_level:thread_link"] == 1
    assert s["planner_groups"] == {"late": 3, "confirmed": 2, "open_question": 0}
    report = (out / REPORT_FILE).read_text("utf-8")
    assert "# Link replay" in report and "not the full announced arrival" in report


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
