"""The nightly `events` step (plan S9): `delay_events.source: store` rebuilds the package's
`delay_events` from the stored readings; `export` (the default) leaves the export's package as
it was. Synthetic package and `example.test` senders only."""

import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
import yaml

from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.machine import MachineLockError
from innova_agent.nightly.runner import run_nightly
from steps.s01_email_in.export import run_export
from steps.s01_email_in.package import read_manifest
from steps.s02_delay_event.extract import reading_key
from steps.s02_delay_event.llm_v3 import V3Reading
from steps.s03_po_line.delay_events import EVENT_COLUMNS, EmailInput
from steps.s03_po_line.package_events import (
    EventsError,
    InMemoryEventInputs,
    events_table,
    write_delay_events,
)
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.nightly.config import NightlyConfig, ReadingKeyConfig, load_config
from tests.nightly_helpers import (
    OWN_DOMAIN,
    OpenLine,
    at,
    build_erp_source,
    export_section,
    open_po_line,
    write_mbox,
)

AS_OF = date(2025, 6, 16)
SUBJECT = "Ritardo consegna"
SUPPLIER = "supplier.example.test"
EMAIL_ID = "synthetic-email-0001"
STORE_KEY = {"provider": "fake", "model": "fake-model", "prompt_version": "v3"}


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def source(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_erp_source(original, tmp_path_factory.mktemp("erp") / "erp.duckdb")


@pytest.fixture(scope="module")
def po(original: Path) -> OpenLine:
    return open_po_line(original, AS_OF)


def _config(tmp_path: Path, source: Path, *, store: bool, skip_events: bool = False) -> Path:
    skip = ("risk_scores", "delay_events") if skip_events else ("risk_scores",)
    raw: dict[str, Any] = {
        "output_root": "out",
        "export": export_section(source, skip=skip),
        "extract": {
            "mailbox": {"kind": "mbox", "path": write_mbox(tmp_path / "in.mbox", []).name},
            "own_domains": [OWN_DOMAIN],
        },
    }
    if store:
        raw["extract"]["readings"] = "v2"
        raw["stores"] = {"root": "stores"}
        raw["delay_events"] = {"source": "store", "reading_key": STORE_KEY}
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _email(po: OpenLine, email_id: str = EMAIL_ID, sent: date = AS_OF) -> EmailInput:
    """A supplier email quoting the PO line's order and item with a new arrival date."""
    reading = V3Reading.model_validate(
        {
            "event_type": "new_delivery_date",
            "sender_role": "supplier",
            "affects_delivery": True,
            "reason_category": "production_capacity",
            "reason_summary": "synthetic",
            "order_numbers": [po.n],
            "supplier_refs": [],
            "lines": [
                {
                    "order_number": po.n,
                    "item_code": po.item,
                    "quantity": po.qty,
                    "new_date": "2025-07-10",
                    "date_kind": "arrival",
                }
            ],
            "proposed_date": None,
            "confidence": "high",
        }
    )
    return EmailInput(
        email_id=email_id,
        sent_at=at(sent),
        thread_id=f"thread-{email_id}",
        in_reply_to="",
        sender_key=SUPPLIER,
        sender_domain=SUPPLIER,
        subject=SUBJECT,
        body=f"Ordine {po.n}: nuova data di consegna 10/07/2025",
        reading=reading,
    )


def test_a_date_only_in_the_own_pdf_is_written_as_explicit(
    original: Path, po: OpenLine, tmp_path: Path
) -> None:
    # Part A lists no `explicit_pdf`: the written table must still pass the contract check
    email = _email(po)
    pdf_only = replace(
        email, body=f"Ordine {po.n}: vedi conferma allegata", pdf_text="Consegna: 10/07/2025"
    )
    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    cfg = load_config(_config(tmp_path, tmp_path / "unused.duckdb", store=True))

    counts = write_delay_events(package, InMemoryEventInputs([pdf_only]), cfg.extract, AS_OF)

    assert counts["delay_events"] == 1
    assert check_package(package).row_counts["delay_events"] == 1
    [row] = pq.read_table(package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).to_pylist()
    assert (row["date_status"], row["new_date"]) == ("explicit", date(2025, 7, 10))


def _unread(email_id: str, sent: date = AS_OF) -> EmailInput:
    return EmailInput(email_id, at(sent), f"thread-{email_id}", "", SUPPLIER, SUPPLIER, "", "")


def _log(cfg: NightlyConfig) -> list[dict[str, Any]]:
    return [json.loads(line) for line in cfg.log_path.read_text("utf-8").splitlines()]


def _contract_files(package: Path) -> dict[str, bytes]:
    root = package / cs.CONTRACT_DIR
    return {p.name: p.read_bytes() for p in sorted(root.iterdir()) if p.suffix == ".parquet"}


# ---- source: export ------------------------------------------------------------------------------
def test_export_source_package_is_the_export_byte_for_byte(source: Path, tmp_path: Path) -> None:
    cfg = load_config(_config(tmp_path, source, store=False))
    assert cfg.delay_events.source == "export"

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=InMemoryEventInputs([]))

    assert outcome.ok and outcome.package is not None
    assert "events" not in outcome.steps  # the reader is ignored with source: export
    assert cfg.export is not None
    reference = tmp_path / "reference"
    run_export(cfg.export, reference, AS_OF)  # the export as it was before the events step
    assert _contract_files(outcome.package) == _contract_files(reference)
    ours, theirs = read_manifest(outcome.package), read_manifest(reference)
    ours.pop("generated_at"), theirs.pop("generated_at")
    assert ours == theirs
    assert [r["step"] for r in _log(cfg)] == ["package", "analytics", "swap", "run"]


# ---- source: store -------------------------------------------------------------------------------
def test_store_source_writes_delay_events_that_pass_the_contract(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, store=True, skip_events=True))
    later = AS_OF + timedelta(days=1)
    reader = InMemoryEventInputs(
        [_email(po), _unread("synthetic-email-0002"), _email(po, "x", later)]
    )

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=reader)

    assert outcome.ok, outcome.error
    package = check_package(cfg.current)
    assert package.row_counts["delay_events"] == 1
    table = pq.read_table(cfg.current / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file)
    assert table.schema.equals(cs.DELAY_EVENTS.schema)
    row = table.to_pylist()[0]
    assert (row["a"], row["s"], row["n"], row["r"]) == (po.a, po.s, po.n, po.r)
    assert row["new_date"] == date(2025, 7, 10) and row["selection_reason"] is None
    assert read_manifest(cfg.current)["row_counts"]["delay_events"] == 1
    events = outcome.steps["events"]
    assert events["emails"] == 2 and events["emails_read"] == 1 and events["delay_events"] == 1
    assert [r["step"] for r in _log(cfg)] == ["package", "events", "analytics", "swap", "run"]


@pytest.mark.parametrize(
    ("stored", "contract"),
    [
        ("explicit", "explicit"),
        ("explicit_pdf", "explicit"),  # the PDF detail stays in the extraction store
        ("relative_ok", "relative_ok"),
        ("relative_recomputed", "relative_recomputed"),
    ],
)
def test_delay_events_carry_only_the_contracts_date_status(stored: str, contract: str) -> None:
    row = {c: None for c in EVENT_COLUMNS} | {"date_status": stored}
    assert events_table([row]).column("date_status").to_pylist() == [contract]
    assert contract in cs.DELAY_EVENTS.enums["date_status"]


@pytest.mark.parametrize("own", [True, False], ids=["the night's own key", "another key"])
def test_the_events_counts_say_when_the_extract_key_differs(
    source: Path, po: OpenLine, tmp_path: Path, own: bool
) -> None:
    cfg = load_config(_config(tmp_path, source, store=True, skip_events=True))
    assert cfg.extract is not None
    if own:
        key = ReadingKeyConfig(**asdict(reading_key(cfg.extract)))
        cfg = cfg.model_copy(
            update={"delay_events": cfg.delay_events.model_copy(update={"reading_key": key})}
        )

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=InMemoryEventInputs([_email(po)]))

    assert outcome.ok, outcome.error
    assert outcome.steps["events"]["extract_key_differs"] == int(not own)
    record = next(r for r in _log(cfg) if r["step"] == "events")
    assert record["counts"]["extract_key_differs"] == int(not own)


def test_store_source_ignores_a_configured_delay_events_view(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, store=True))
    assert cfg.export is not None and "delay_events" in cfg.export.tables

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=InMemoryEventInputs([]))

    assert outcome.ok, outcome.error
    assert check_package(cfg.current).row_counts["delay_events"] == 0  # silver's rows not read


def test_a_reader_leaking_later_mail_is_cut_at_as_of(
    original: Path, po: OpenLine, tmp_path: Path
) -> None:
    class Leaky:
        def emails(self, as_of: date) -> Iterable[EmailInput]:
            return [_email(po), _email(po, "later", as_of + timedelta(days=3))]

    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    cfg = load_config(_config(tmp_path, tmp_path / "unused.duckdb", store=True))

    counts = write_delay_events(package, Leaky(), cfg.extract, AS_OF)

    assert counts["emails"] == 1 and counts["emails_after_as_of"] == 1
    assert counts["delay_events"] == 1


def test_store_without_a_reader_fails_and_keeps_current(source: Path, tmp_path: Path) -> None:
    cfg = load_config(_config(tmp_path, source, store=False))
    assert run_nightly(cfg, ("export",), AS_OF).ok
    before = os.readlink(cfg.current)
    store = cfg.model_copy(
        update={"delay_events": cfg.delay_events.model_copy(update={"source": "store"})}
    )

    outcome = run_nightly(store, ("export",), AS_OF)

    assert not outcome.ok and outcome.failed_step == "events"
    assert outcome.error is not None and "no store reader" in outcome.error
    assert os.readlink(cfg.current) == before
    assert sorted(p.name for p in cfg.packages_dir.iterdir()) == [Path(before).name]
    last = _log(cfg)[-2:]
    assert [(r["step"], r["status"]) for r in last] == [("events", "failed"), ("run", "failed")]


def test_a_failing_events_step_removes_the_new_folder(source: Path, tmp_path: Path) -> None:
    class Broken:
        def emails(self, as_of: date) -> Iterable[EmailInput]:
            raise RuntimeError(f"cannot open {SUPPLIER}")

    cfg = load_config(_config(tmp_path, source, store=True, skip_events=True))

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=Broken())

    assert not outcome.ok and outcome.failed_step == "events"
    assert outcome.error == "RuntimeError (details withheld)"
    assert list(cfg.packages_dir.iterdir()) == [] and not cfg.current.exists()
    assert SUPPLIER not in cfg.log_path.read_text("utf-8")


def test_store_needs_the_extract_section(original: Path, tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    with pytest.raises(EventsError, match="extract section"):
        write_delay_events(package, InMemoryEventInputs([]), None, AS_OF)


# ---- machine lock and log ------------------------------------------------------------------------
def test_machine_lock_refuses_a_real_export_before_any_step(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MACHINE", "laptop")
    cfg = load_config(_config(tmp_path, source, store=True, skip_events=True))
    assert cfg.export is not None
    real = cfg.model_copy(update={"export": cfg.export.model_copy(update={"synthetic": False})})

    with pytest.raises(MachineLockError):
        run_nightly(real, ("export",), AS_OF, events_reader=InMemoryEventInputs([]))

    assert not cfg.packages_dir.exists() or list(cfg.packages_dir.iterdir()) == []


def test_machine_lock_refuses_a_real_package_before_reading(
    original: Path, po: OpenLine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MACHINE", "laptop")
    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    manifest = package / cs.CONTRACT_DIR / cs.MANIFEST
    manifest.write_text(
        json.dumps({**json.loads(manifest.read_text("utf-8")), "synthetic": False}), "utf-8"
    )
    before = (package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).read_bytes()
    cfg = load_config(_config(tmp_path, tmp_path / "unused.duckdb", store=True))

    with pytest.raises(MachineLockError):
        write_delay_events(package, InMemoryEventInputs([_email(po)]), cfg.extract, AS_OF)

    assert (package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).read_bytes() == before


def test_the_events_log_holds_counts_only(source: Path, po: OpenLine, tmp_path: Path) -> None:
    cfg = load_config(_config(tmp_path, source, store=True, skip_events=True))

    assert run_nightly(cfg, ("export",), AS_OF, events_reader=InMemoryEventInputs([_email(po)])).ok

    record = next(r for r in _log(cfg) if r["step"] == "events")
    assert set(record) == {"ts", "run_id", "as_of", "step", "status", "seconds", "counts"}
    assert all(isinstance(v, int) for v in record["counts"].values())
    text = cfg.log_path.read_text("utf-8")
    for value in (EMAIL_ID, SUBJECT, SUPPLIER, po.item, "2025-07-10"):
        assert value not in text
