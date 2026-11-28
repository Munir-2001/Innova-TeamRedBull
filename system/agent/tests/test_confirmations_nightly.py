"""The nightly `confirmations` step and its store: stored readings -> the bridge -> stored checks.
Generated fixtures only: every code, number, date and account is invented."""

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest
import yaml

from innova_agent.cli import main
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.confirmations import (
    CASES,
    NotSyntheticError,
    seed_confirmations,
)
from innova_agent.nightly.runner import run_nightly
from steps.confirmations.read import (
    ConfirmationDocument,
    ConfirmationReading,
    DateValue,
    NumberValue,
    OrderRef,
)
from steps.confirmations.read import ConfirmationLine as ReadLine
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line import confirmations_nightly
from steps.s03_po_line.confirmations_nightly import CHECK_VERSION, run_confirmations
from steps.s03_po_line.confirmations_store import ConfirmationsStore, result_from_json
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import NightlyConfigError, load_config
from tests.nightly_helpers import build_erp_source, export_section

SUP, OTHER = "S-0001", "S-0002"
ITEM_A, ITEM_B, ITEM_X = "N900100A", "N900200B", "N900999X"
D_ORDER = dt.date(2025, 11, 1)
D_ORIG = dt.date(2025, 12, 10)
SENT = dt.date(2025, 11, 20)
EXPORT = dt.date(2025, 12, 31)
PRICE = 2.5


# --- builders ----------------------------------------------------------------------------------


def _num(v: str | None) -> NumberValue:
    if v is None:
        return NumberValue(text=None, value=None, flag="missing")
    return NumberValue(text=v, value=Decimal(v), flag="ok")


def _date(d: dt.date | None) -> DateValue:
    if d is None:
        return DateValue(text=None, value=None, flag="missing")
    return DateValue(text=d.isoformat(), value=d, flag="ok")


def _line(item: str = ITEM_A, qty: str = "60", price: str = "2.50", when: dt.date = D_ORIG):
    return ReadLine(
        order_ref=None,
        innova_item=item,
        supplier_item=None,
        item_fix=None,
        quantity=_num(qty),
        unit_text="PZ",
        unit="NR",
        unit_price=_num(price),
        discount=_num(None),
        line_amount=_num(None),
        date=_date(when),
        date_label=None,
        date_kind="delivery",
        date_kind_source="label",
        requested_date=_date(None),
        evidence=None,
        coerced={},
    )


def _doc(lines: list[ReadLine], number: str | None = "8036", **extra: Any) -> ConfirmationDocument:
    ref = OrderRef(
        text=number or "x",
        label="order",
        number=number,
        series="",
        order_date=None,
        year=2025,
        flag="ok",
    )
    values: dict[str, Any] = {
        "doc_type": "order_confirmation",
        "supplier_doc_number": "OC-1",
        "doc_date": _date(SENT),
        "revision_text": None,
        "order_refs": [ref],
        "order_ref": ref,
        "order_ref_source": "label",
        "currency_text": "EUR",
        "number_style": "it",
        "lines": lines,
        "coerced": {},
        "usable": True,
        "unusable_reason": None,
        "lines_check": "ok",
        "values_checked": True,
    }
    return ConfirmationDocument(**(values | extra))


def _reading(*docs: ConfirmationDocument, status: str = "ok") -> ConfirmationReading:
    return ConfirmationReading(status=status, model="fake", n_pdfs=1, documents=list(docs))  # type: ignore[arg-type]


def _package(root: Path, *, synthetic: bool = True, late_order: bool = False) -> Path:
    """Order 8036 (two lines, supplier S-0001); order 8037 entered on D_ORDER or, with
    `late_order`, after the email."""
    contract = root / cs.CONTRACT_DIR
    contract.mkdir(parents=True)
    late = SENT + dt.timedelta(days=5) if late_order else D_ORDER
    rows = [
        ("2025", "", "8036", "1", SUP, ITEM_A, 60.0, PRICE, D_ORDER, D_ORIG),
        ("2025", "", "8036", "2", SUP, ITEM_B, 5.0, 4.0, D_ORDER, D_ORIG),
        ("2025", "", "8037", "1", OTHER, ITEM_A, 60.0, PRICE, late, D_ORIG),
    ]
    with duckdb.connect() as con:
        con.execute(
            "CREATE TABLE p (a TEXT, s TEXT, n TEXT, r TEXT, supplier TEXT, item TEXT, qty DOUBLE, "
            "price DOUBLE, d_order DATE, d_original DATE, d_received DATE, d_due DATE)"
        )
        con.executemany("INSERT INTO p VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)", rows)
        con.execute(f"COPY p TO '{contract / cs.PO_LINES.file}' (FORMAT parquet)")
        con.execute("CREATE TABLE i AS SELECT 'N900100A' ar_codart, 'S-0001' ar_forn, '' ar_forn2")
        con.execute(f"COPY i TO '{contract / cs.ITEM_MASTER.file}' (FORMAT parquet)")
    manifest = {"export_date": EXPORT.isoformat(), "synthetic": synthetic}
    (contract / cs.MANIFEST).write_text(json.dumps(manifest), "utf-8")
    return root


def _both() -> list[ReadLine]:
    return [_line(), _line(ITEM_B, "5", "4.00")]


def _run(store: Path, package: Path, as_of: dt.date = EXPORT, **kw: Any) -> dict[str, int]:
    return run_confirmations(store, package, as_of, run_id="t", synthetic=True, **kw)


def _rows(store: Path, as_of: dt.date = EXPORT) -> list[dict[str, Any]]:
    with ConfirmationsStore.read_only(store) as s:
        return s.latest_checks(as_of, CHECK_VERSION)


# --- the step, table-driven --------------------------------------------------------------------

CASES_TABLE: list[tuple[str, ConfirmationReading, tuple[Any, ...]]] = [
    ("as ordered", _reading(_doc(_both())), ("checked", None, "matched", None)),
    (
        "quantity",
        _reading(_doc([_line(qty="50"), _line(ITEM_B, "5", "4.00")])),
        ("checked", None, "mismatch", "quantity"),
    ),
    (
        "higher price",
        _reading(_doc([_line(price="2.90"), _line(ITEM_B, "5", "4.00")])),
        ("checked", None, "mismatch", "price"),
    ),
    (
        "late date",
        _reading(_doc([_line(when=D_ORIG + dt.timedelta(days=9)), _line(ITEM_B, "5", "4.00")])),
        ("checked", None, "mismatch", "date"),
    ),
    (
        "wrong item",
        _reading(_doc([_line(ITEM_X), _line(ITEM_B, "5", "4.00")])),
        ("checked", None, "mismatch", "item"),
    ),
    (
        "unknown order number",
        _reading(_doc(_both(), number="9999")),
        ("checked", None, "mismatch", "po"),
    ),
    (
        "order number not chosen",
        _reading(_doc(_both(), order_ref_source="ambiguous")),
        ("to_check", "po_ref_unclear", None, None),
    ),
    (
        "values not checked on the PDF",
        _reading(_doc(_both(), values_checked=False)),
        ("to_check", "values_not_checked", None, None),
    ),
    (
        "not a confirmation",
        _reading(_doc(_both(), usable=False, unusable_reason="not_a_confirmation")),
        ("not_confirmation", "not_a_confirmation", None, None),
    ),
    (
        "reading failed",
        _reading(status="invalid_json"),
        ("to_check", "reading_invalid_json", None, None),
    ),
    ("no document", _reading(), ("to_check", "no_documents", None, None)),
]


@pytest.mark.parametrize(
    ("reading", "want"), [(r, w) for _, r, w in CASES_TABLE], ids=[n for n, _, _ in CASES_TABLE]
)
def test_one_reading(reading: ConfirmationReading, want: tuple[Any, ...], tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        assert s.insert_reading("e-1", SENT, reading, source="test", synthetic=True)
    counts = _run(store, package)
    (row,) = _rows(store)
    assert (row["status"], row["reason"], row["verdict"], row["fields"]) == want
    assert counts["checked_now"] == 1 and counts["documents"] == 1
    assert row["synthetic"] is True and row["package_export_date"] == EXPORT
    if want[2] is not None:  # compared: the order and its supplier are stored
        assert row["supplier"] in (SUP, None) and row["n_ok"] is not None


def test_a_mismatch_keeps_po_and_confirmed_values(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    reading = _reading(_doc([_line(qty="50"), _line(ITEM_B, "5", "4.00")]))
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, reading, source="test", synthetic=True)
    _run(store, package)
    (row,) = _rows(store)
    assert (row["po_a"], row["po_s"], row["po_n"], row["supplier"]) == ("2025", "", "8036", SUP)
    (mismatch,) = result_from_json(row["result_json"])["mismatches"]
    assert mismatch["kind"] == "quantity" and mismatch["po_line_no"] == [1]
    assert mismatch["po_value"] == "60" and mismatch["confirmed_value"] == "50"
    assert "quote" not in mismatch


def test_counts_by_field(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        for i, (_, reading, _) in enumerate(CASES_TABLE):
            s.insert_reading(f"e-{i}", SENT, reading, source="test", synthetic=True)
    counts = _run(store, package)
    assert counts["readings"] == counts["checked_now"] == len(CASES_TABLE)
    assert counts["verdict_matched"] == 1 and counts["verdict_mismatch"] == 5
    for field in ("quantity", "price", "date", "item", "po"):
        assert counts[f"mismatch_{field}"] == 1
    assert counts["status_to_check"] == 4 and counts["status_not_confirmation"] == 1


# --- idempotent, replay-safe -------------------------------------------------------------------


def test_a_rerun_stores_nothing_new(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, _reading(_doc(_both())), source="test", synthetic=True)
        # first copy wins: a second reading of the same model and prompt is not stored
        assert not s.insert_reading("e-1", SENT, _reading(), source="test", synthetic=True)
    _run(store, package)
    again = _run(store, package)
    assert again.get("checked_now", 0) == 0 and again["already_checked"] == 1
    with ConfirmationsStore.read_only(store) as s:
        assert s.counts() == {"confirmation_readings": 1, "confirmation_checks": 1}


def test_a_new_rules_version_checks_again_beside_the_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, _reading(_doc(_both())), source="test", synthetic=True)
    _run(store, package)
    monkeypatch.setattr(confirmations_nightly, "CHECK_VERSION", "check-next")
    assert _run(store, package)["checked_now"] == 1
    with ConfirmationsStore.read_only(store) as s:
        assert s.counts()["confirmation_checks"] == 2
        assert len(s.latest_checks(EXPORT, "check-next")) == 1


def test_only_emails_sent_by_as_of(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, _reading(_doc(_both())), source="test", synthetic=True)
    before = _run(store, package, SENT - dt.timedelta(days=1))
    assert before.get("readings", 0) == 0 and _rows(store) == []
    assert _run(store, package, SENT)["checked_now"] == 1  # sent on as_of: known that day
    assert _rows(store, SENT - dt.timedelta(days=1)) == [] and len(_rows(store, SENT)) == 1


def test_an_order_entered_after_the_email_is_not_found(tmp_path: Path) -> None:
    package = _package(tmp_path / "pkg", late_order=True)
    store = tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        s.insert_reading(
            "e-1", SENT, _reading(_doc([_line()], number="8037")), source="t", synthetic=True
        )
    _run(store, package)
    (row,) = _rows(store)
    assert (row["verdict"], row["fields"], row["po_n"]) == ("mismatch", "po", None)


def test_the_newest_reading_of_an_email_is_shown(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    old = _reading(_doc([_line(qty="50"), _line(ITEM_B, "5", "4.00")]))
    new = _reading(_doc(_both())).model_copy(update={"prompt_version": "conf-new"})
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, old, source="test", synthetic=True)
    _run(store, package)
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-1", SENT, new, source="test", synthetic=True)
    _run(store, package)
    (row,) = _rows(store)
    assert (row["prompt_version"], row["verdict"]) == ("conf-new", "matched")


def test_confirmation_emails_without_a_reading_are_counted(tmp_path: Path) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    key = ReadingKey("fake", "m", "v3")
    readings = tmp_path / "readings.duckdb"
    with ReadingsStore(readings) as r:
        for i, (event, sent) in enumerate(
            [
                ("order_confirmation", SENT),
                ("order_confirmation", SENT),
                ("delay", SENT),
                ("order_confirmation", EXPORT + dt.timedelta(days=1)),
            ]
        ):
            run = {
                "run_id": "t",
                "message_id": f"e-{i}",
                "provider": "fake",
                "model": "m",
                "prompt_version": "v3",
                "attempt": 1,
                "status": "ok",
                "sent_date": sent,
                "event_type": event,
            }
            r.insert_reading(run, [])
    with ConfirmationsStore(store) as s:
        s.insert_reading("e-0", SENT, _reading(_doc(_both())), source="test", synthetic=True)
    counts = _run(store, package, readings=readings, reading_key=key)
    assert counts["confirmation_emails"] == 2 and counts["confirmation_emails_not_read"] == 1


def test_synthetic_mark(tmp_path: Path) -> None:
    store = tmp_path / "conf.duckdb"
    with ConfirmationsStore(store) as s:
        assert s.synthetic() is None
        s.insert_reading("e-1", SENT, _reading(), source="test", synthetic=True)
        assert s.synthetic() is True
        s.insert_reading("e-2", SENT, _reading(), source="import", synthetic=False)
        assert s.synthetic() is False


# --- the synthetic seed (e2e, demos) -----------------------------------------------------------


@pytest.fixture(scope="module")
def chain(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("chain")
    write_contract(ChainConfig(), out)
    return out


def test_seed_on_the_synthetic_package(chain: Path, tmp_path: Path) -> None:
    counts = seed_confirmations(chain, tmp_path / "conf.duckdb")
    assert counts["readings_stored"] == counts["checked_now"] == len(CASES)
    assert counts["verdict_matched"] == 1 and counts["verdict_mismatch"] == 4
    for field in ("quantity", "price", "date", "item"):
        assert counts[f"mismatch_{field}"] == 1
    assert counts["status_to_check"] == 1 and counts["status_not_confirmation"] == 1
    again = seed_confirmations(chain, tmp_path / "conf.duckdb")
    assert again["readings_stored"] == 0 and again["already_checked"] == len(CASES)


def test_seed_refuses_a_package_not_marked_synthetic(tmp_path: Path) -> None:
    package = _package(tmp_path / "pkg", synthetic=False)
    with pytest.raises(NotSyntheticError):
        seed_confirmations(package, tmp_path / "conf.duckdb")
    assert not (tmp_path / "conf.duckdb").exists()


# --- the CLI -----------------------------------------------------------------------------------


def test_cli_import_then_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], silver: None
) -> None:
    package, store = _package(tmp_path / "pkg"), tmp_path / "conf.duckdb"
    reading = tmp_path / "reading.json"
    reading.write_text(
        _reading(_doc([_line(qty="50"), _line(ITEM_B, "5", "4.00")])).model_dump_json()
    )
    args = ["confirmations", "import-reading", "--store", str(store), "--email-id", "e-1"]
    assert main([*args, "--sent-date", SENT.isoformat(), str(reading)]) == 0
    assert main([*args, "--sent-date", SENT.isoformat(), str(reading)]) == 0
    assert main(["confirmations", "check", "--store", str(store), "--package", str(package)]) == 0
    out = capsys.readouterr().out
    assert "readings stored 1" in out and "already stored 1" in out
    assert "mismatch_quantity 1" in out and ITEM_A not in out and "8036" not in out
    with ConfirmationsStore.read_only(store) as s:
        assert s.synthetic() is False  # an imported reading is real data


def test_cli_refuses_a_real_reading_on_a_laptop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], laptop: None
) -> None:
    reading = tmp_path / "reading.json"
    reading.write_text(_reading().model_dump_json())
    args = ["confirmations", "import-reading", "--store", str(tmp_path / "c.duckdb")]
    code = main([*args, "--email-id", "e-1", "--sent-date", SENT.isoformat(), str(reading)])
    assert code == 2 and not (tmp_path / "c.duckdb").exists()


# --- the nightly runner ------------------------------------------------------------------------


def test_confirmations_need_stores_root(tmp_path: Path) -> None:
    path = tmp_path / "n.yaml"
    path.write_text(yaml.safe_dump({"output_root": "out", "confirmations": {}}), "utf-8")
    with pytest.raises(NightlyConfigError, match="confirmations needs stores.root"):
        load_config(path)


def test_the_night_checks_the_stored_readings(chain: Path, tmp_path: Path) -> None:
    source = build_erp_source(chain, tmp_path / "erp.duckdb")
    raw = {
        "output_root": "out",
        "export": export_section(source, skip=("risk_scores",)),
        "stores": {"root": "stores"},
        "confirmations": {},
    }
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), "utf-8")
    cfg = load_config(path)
    assert cfg.stores.confirmations is not None
    seed_confirmations(chain, tmp_path / "seed.duckdb")  # the same readings, via the seed
    with ConfirmationsStore.read_only(tmp_path / "seed.duckdb") as seeded:
        stored = seeded.readings_until(EXPORT.replace(year=2100))
    with ConfirmationsStore(cfg.stores.confirmations) as s:
        for (email_id, _, _), sent, reading in stored:
            s.insert_reading(email_id, sent, reading, source="test", synthetic=True)
    as_of = dt.date.fromisoformat(
        json.loads((chain / cs.CONTRACT_DIR / cs.MANIFEST).read_text())["export_date"]
    )
    outcome = run_nightly(cfg, ("export",), as_of)
    assert outcome.ok, outcome.error
    assert outcome.steps["confirmations"]["checked_now"] == len(CASES)
    log = [json.loads(x) for x in cfg.log_path.read_text("utf-8").splitlines()]
    assert [r["step"] for r in log] == ["package", "confirmations", "analytics", "swap", "run"]
    again = run_nightly(cfg, ("export",), as_of)
    assert again.steps["confirmations"]["already_checked"] == len(CASES)
