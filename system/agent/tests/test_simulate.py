"""`innova-agent simulate` / `sim-compare` (#51): the daily run replayed day by day on a private
copy of a synthetic package. Source untouched, byte-equal reruns, resume, root placement, compare
counts and no ids in any output."""

import hashlib
import json
import shutil
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
import yaml

from innova_agent import cli
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.machine import MachineLockError, repo_root
from innova_agent.nightly.simulate import (
    DAYS_DIR,
    DIGESTS_DIR,
    LOG_FILE,
    SIM_FILE,
    WORK_DIR,
    SimConfig,
    SimError,
    _chunks,
    compare_sims,
    default_workers,
    run_simulation,
)
from innova_agent.pipeline.options import PipelineOptions
from steps.s01_email_in.mail_store import MailStore
from steps.s01_email_in.mailbox import parse_message
from steps.s02_delay_event.readings_store import ReadingsStore
from steps.s03_po_line.delay_events import EmailInput
from steps.s03_po_line.package_events import EventsError, InMemoryEventInputs
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import ExtractConfig
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    at,
    export_section,
    mail_bytes,
    open_po_line,
)

START, END = date(2025, 6, 15), date(2025, 6, 17)  # a Sunday and the two busiest days
FAST = PipelineOptions(include_predicted=False)


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


def _tree_sha(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def _cfg(package: Path, root: Path, **changes: Any) -> SimConfig:
    return replace(SimConfig(package, root, START, END, options=FAST), **changes)


def _day_files(folder: Path) -> dict[str, bytes]:
    return {
        f"{sub}/{p.name}": p.read_bytes()
        for sub in (DAYS_DIR, DIGESTS_DIR)
        for p in sorted((folder / sub).glob("*.json"))
    }


def test_source_unchanged_and_layout(package: Path, tmp_path: Path) -> None:
    before = _tree_sha(package)

    out = run_simulation(_cfg(package, tmp_path / "sims"))

    assert _tree_sha(package) == before
    assert out.days_run == 3 and out.days_skipped == 0
    assert (out.folder / "package" / cs.CONTRACT_DIR / cs.MANIFEST).is_file()
    assert sorted(p.name for p in (out.folder / DAYS_DIR).iterdir()) == [
        "2025-06-15.json",
        "2025-06-16.json",
        "2025-06-17.json",
    ]
    sim = json.loads((out.folder / SIM_FILE).read_text("utf-8"))
    assert sim["status"] == "done" and sim["sim_id"] == out.sim_id == out.folder.name
    busy = json.loads((out.folder / DAYS_DIR / "2025-06-16.json").read_text("utf-8"))
    assert busy["emails"] > 0 and busy["events"] == busy["announced"] > 0
    assert sum(busy["by_urgency"].values()) == busy["events"]
    assert len(busy["event_keys_sha256"]) == 64


def test_rerun_is_byte_equal(package: Path, tmp_path: Path) -> None:
    one = run_simulation(_cfg(package, tmp_path / "one"))
    two = run_simulation(_cfg(package, tmp_path / "two"))

    assert one.sim_id == two.sim_id
    assert _day_files(one.folder) == _day_files(two.folder)
    assert (one.folder / SIM_FILE).read_bytes() == (two.folder / SIM_FILE).read_bytes()


def test_resume_skips_done_days(package: Path, tmp_path: Path) -> None:
    first = run_simulation(_cfg(package, tmp_path))
    before = _day_files(first.folder)
    (first.folder / DAYS_DIR / "2025-06-16.json").unlink()
    (first.folder / DIGESTS_DIR / "2025-06-17.json").write_text("{broken", "utf-8")

    with pytest.raises(SimError, match="--resume"):
        run_simulation(_cfg(package, tmp_path))
    again = run_simulation(_cfg(package, tmp_path), resume=True)

    assert (again.days_run, again.days_skipped) == (2, 1)
    assert _day_files(again.folder) == before
    log = [json.loads(x) for x in (first.folder / LOG_FILE).read_text("utf-8").splitlines()]
    assert [r["status"] for r in log[-3:]] == ["skipped", "done", "done"]


def test_another_range_is_another_sim(package: Path, tmp_path: Path) -> None:
    a = run_simulation(_cfg(package, tmp_path))
    b = run_simulation(_cfg(package, tmp_path, end=START))
    assert a.sim_id != b.sim_id and b.days_run == 1


@pytest.mark.parametrize(
    ("where", "refused"),
    [
        ("outside", False),
        ("inside_package", True),
        ("package_inside_root", True),
        ("inside_data_dir", True),
        ("inside_repo", True),
    ],
)
def test_root_placement(
    where: str,
    refused: bool,
    package: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data_dir"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    from innova_agent.config import get_settings

    get_settings.cache_clear()
    source = tmp_path / "src"
    shutil.copytree(package / cs.CONTRACT_DIR, source / cs.CONTRACT_DIR)
    repo = repo_root()
    assert repo is not None
    root = {
        "outside": tmp_path / "sims",
        "inside_package": source / "sims",
        "package_inside_root": tmp_path,
        "inside_data_dir": data_dir / "sims",
        "inside_repo": repo / "var" / "sims-never-created",
    }[where]
    cfg = _cfg(source, root, end=START)
    if refused:
        with pytest.raises(SimError, match="refused"):
            run_simulation(cfg)
        assert not (repo / "var" / "sims-never-created").exists()
    else:
        assert run_simulation(cfg).days_run == 1


def test_machine_lock_refuses_a_real_package(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MACHINE", "laptop")
    source = tmp_path / "src"
    shutil.copytree(package / cs.CONTRACT_DIR, source / cs.CONTRACT_DIR)
    manifest = source / cs.CONTRACT_DIR / cs.MANIFEST
    manifest.write_text(
        json.dumps({**json.loads(manifest.read_text("utf-8")), "synthetic": False}), "utf-8"
    )
    with pytest.raises(MachineLockError):
        run_simulation(_cfg(source, tmp_path / "sims"))
    assert not (tmp_path / "sims").exists()


def test_compare_counts(package: Path, tmp_path: Path) -> None:
    a = run_simulation(_cfg(package, tmp_path / "a"))
    b = run_simulation(_cfg(package, tmp_path / "b", start=date(2025, 6, 16)))
    # B with one event of 16 June changed and one dropped
    digest = b.folder / DIGESTS_DIR / "2025-06-16.json"
    rec = json.loads(digest.read_text("utf-8"))
    keys = sorted(rec["events"])
    assert len(keys) >= 2
    rec["events"][keys[0]] = "0" * 16
    del rec["events"][keys[1]]
    digest.write_text(json.dumps(rec), "utf-8")

    same = compare_sims(a.folder, a.folder)
    report = compare_sims(a.folder, b.folder)

    assert same["events"]["changed"] == same["events"]["only_a"] == same["events"]["only_b"] == 0
    assert report["days"] == 3 and report["days_only_a"] == 1 and report["days_only_b"] == 0
    day = report["per_day"]["2025-06-16"]
    assert day["events"]["changed"] == 1 and day["events"]["only_a"] == 1
    assert report["events"]["only_b"] == 0
    total_a, total_b = report["totals"]["events"]
    a15 = json.loads((a.folder / DAYS_DIR / "2025-06-15.json").read_text("utf-8"))["events"]
    assert total_a - total_b == a15


def _store_email(package: Path) -> EmailInput:
    """One read email of 16 June quoting an open PO line, with a new date."""
    po = open_po_line(package, date(2025, 6, 16))
    from steps.s02_delay_event.llm_v3 import V3Reading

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
    sender = "supplier.example.test"
    return EmailInput(
        "synthetic-email-0001",
        at(date(2025, 6, 16)),
        "thread-1",
        "",
        sender,
        sender,
        "Ritardo",
        f"Ordine {po.n}: nuova data 10/07/2025",
        reading,
    )


STORE_EXTRACT = ExtractConfig.model_validate(
    {"mailbox": {"kind": "mbox", "path": "unused.mbox"}, "own_domains": [OWN_DOMAIN]}
)


def test_store_source_rebuilds_events_each_day(package: Path, tmp_path: Path) -> None:
    cfg = _cfg(package, tmp_path / "sims", source="store", extract=STORE_EXTRACT)

    with pytest.raises(SimError, match="reader"):
        run_simulation(cfg)
    out = run_simulation(cfg, events_reader=InMemoryEventInputs([_store_email(package)]))

    days = {
        p.stem: json.loads(p.read_text("utf-8")) for p in (out.folder / DAYS_DIR).glob("*.json")
    }
    assert days["2025-06-15"]["events_step"]["delay_events"] == 0
    assert days["2025-06-16"]["events_step"]["delay_events"] == 1
    assert days["2025-06-16"]["emails"] == 1 and days["2025-06-17"]["emails"] == 0
    assert days["2025-06-17"]["events_step"]["delay_events"] == 1  # kept, sent before


def test_no_ids_in_outputs(package: Path, tmp_path: Path) -> None:
    out = run_simulation(_cfg(package, tmp_path / "sims"))
    events = package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file
    with duckdb.connect() as con:
        rows = con.execute(
            "SELECT email_id, n, item, po_supplier FROM read_parquet(?) "
            "WHERE sent_date BETWEEN ? AND ?",
            [str(events), START, END],
        ).fetchall()
    secrets = {str(v) for row in rows for v in row if v is not None and len(str(v)) >= 4}
    assert secrets
    texts = [
        p.read_text("utf-8")
        for p in out.folder.rglob("*")
        if p.is_file() and "package" not in p.relative_to(out.folder).parts
    ]
    report = json.dumps(compare_sims(out.folder, out.folder))
    for value in secrets:
        assert all(value not in t for t in [*texts, report])


def test_cli_simulate_and_compare(
    package: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "sims"
    args = ["simulate", "--package", str(package), "--root", str(root)]
    assert cli.main([*args, "--from", "2025-06-16", "--to", "2025-06-16"]) == 0
    folder = next(root.iterdir())
    assert cli.main([*args, "--from", "2025-06-16", "--to", "2025-06-16"]) == 1
    assert "--resume" in capsys.readouterr().err
    assert cli.main([*args, "--from", "2025-06-16", "--to", "2025-06-16", "--source", "store"]) == 1
    assert "S8" in capsys.readouterr().err
    out = tmp_path / "cmp.json"
    assert cli.main(["sim-compare", str(folder), str(folder), "--out", str(out)]) == 0
    assert "only A 0" in capsys.readouterr().out
    assert json.loads(out.read_text("utf-8"))["events"]["changed"] == 0


def _store_args(package: Path, tmp_path: Path) -> tuple[list[str], Path, Path]:
    """The CLI arguments of a one-day `--source store` run on two empty stores at the code's
    schema version, and the two store files."""
    stores = tmp_path / "stores"
    stores.mkdir()
    mail, readings = stores / "mail.duckdb", stores / "readings.duckdb"
    MailStore(mail).close()
    ReadingsStore(readings).close()
    config = tmp_path / "nightly.yaml"
    raw: dict[str, Any] = {
        "output_root": "out",
        "export": export_section(tmp_path / "unused.duckdb"),
        "extract": {
            "mailbox": {"kind": "mbox", "path": "unused.mbox"},
            "own_domains": [OWN_DOMAIN],
        },
    }
    config.write_text(yaml.safe_dump(raw), encoding="utf-8")
    args = ["simulate", "--package", str(package), "--root", str(tmp_path / "sims")]
    args += ["--from", "2025-06-16", "--to", "2025-06-16", "--source", "store"]
    args += ["--config", str(config), "--mail-store", str(mail), "--readings-store", str(readings)]
    return [*args, "--reading-key", "fake/fake-model/v3-test"], mail, readings


def _file_state(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def test_store_source_never_writes_the_stores(
    package: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args, mail, readings = _store_args(package, tmp_path)
    before = {p: _file_state(p) for p in (mail, readings)}

    def no_writable_open(*_: object, **__: object) -> None:
        raise AssertionError("a store was opened for writing")

    # a writable open of a store at the latest version leaves its bytes alone: catch the open
    monkeypatch.setattr("steps.s01_email_in.mail_store.open_store", no_writable_open)
    monkeypatch.setattr("steps.s02_delay_event.readings_store.open_store", no_writable_open)

    assert cli.main(args) == 0
    assert {p: _file_state(p) for p in (mail, readings)} == before
    assert sorted(p.name for p in mail.parent.iterdir()) == [mail.name, readings.name]


def test_a_store_behind_the_code_is_refused(
    package: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args, _, readings = _store_args(package, tmp_path)
    readings.unlink()
    duckdb.connect(str(readings)).close()  # a DuckDB file with no schema_versions: version 0
    before = _file_state(readings)

    assert cli.main(args) == 1
    err = capsys.readouterr().err
    assert "readings store is not at schema version" in err
    assert "Traceback" not in err and len(err.splitlines()) == 1
    assert err.strip().removesuffix(str(readings)).count("/") == 0  # the store's path, no value
    assert _file_state(readings) == before
    assert not (readings.parent / "backups").exists()
    assert not (tmp_path / "sims").exists()


@pytest.mark.parametrize(
    ("key", "code"),
    [("fake/fake-model/v3-test", 0), ("fake/altro-modello/v3-test", 1)],
    ids=["a key read only on a later day", "a key without any reading"],
)
def test_store_source_refuses_only_a_key_without_any_reading(
    package: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], key: str, code: int
) -> None:
    args, mail, readings = _store_args(package, tmp_path)
    day = date(2025, 6, 16)  # the simulated day: its mail is not read yet
    with MailStore(mail) as mails:
        ids = [
            mails.add(parse_message(mail_bytes(_fake_mail(n, sent))), "run-1")
            for n, sent in ((1, day), (2, date(2025, 6, 20)))
        ]
    run = {"run_id": "r1", "message_id": ids[1], "attempt": 1, "status": "ok", "n_lines": 0}
    with ReadingsStore(readings) as store:
        store.insert_reading(
            {**run, "provider": "fake", "model": "fake-model", "prompt_version": "v3-test"}, []
        )

    assert cli.main([*args[:-1], key]) == code

    err = capsys.readouterr().err
    if code:
        assert err.strip() == (
            "no reading under delay_events.reading_key; the store holds 1 other key(s)"
        )
        assert "Traceback" not in err and "altro-modello" not in err and "fake" not in err
    else:
        [done] = (tmp_path / "sims").glob("*/days/2025-06-16.json")
        step = json.loads(done.read_text("utf-8"))["events_step"]
        assert (step["emails"], step["emails_read"], step["readings_for_key"]) == (1, 0, 1)


def _fake_mail(n: int, sent: date) -> FakeMail:
    return FakeMail(
        f"<s{n}@supplier.example.test>", "vendite@supplier.example.test", "Ordine", "t", at(sent)
    )


# ---- parallel days (#51 runtime) ----------------------------------------------------------------
def _run_files(folder: Path) -> dict[str, bytes]:
    """Every file a run writes, the package copy aside: day files, digests, sim.json, the log."""
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.relative_to(folder).parts[0] != "package"
    }


@pytest.mark.parametrize(
    ("options", "end", "workers"),
    [
        (FAST, date(2025, 6, 22), 3),  # 8 days: chunks of 3, 3, 2
        (PipelineOptions(), date(2025, 6, 18), 2),  # with the predicted lines (risk_scores)
        (PipelineOptions(mode="with_slip"), date(2025, 6, 17), 4),  # more workers than days
    ],
    ids=["announced", "with-predicted", "risk-mode"],
)
def test_parallel_days_write_the_bytes_of_a_serial_run(
    package: Path, tmp_path: Path, options: PipelineOptions, end: date, workers: int
) -> None:
    cfg = _cfg(package, tmp_path / "serial", end=end, options=options)
    serial = run_simulation(cfg, workers=1)
    parallel = run_simulation(replace(cfg, root=tmp_path / "parallel"), workers=workers)

    assert parallel.sim_id == serial.sim_id  # the workers are not part of the identity
    assert (parallel.days_run, parallel.days_skipped) == (serial.days_run, 0)
    assert _run_files(parallel.folder) == _run_files(serial.folder)
    assert not (parallel.folder / WORK_DIR).exists()


def test_parallel_resume_fills_the_gaps_in_day_order(package: Path, tmp_path: Path) -> None:
    cfg = _cfg(package, tmp_path, end=date(2025, 6, 21))
    first = run_simulation(cfg, workers=1)
    before = _day_files(first.folder)
    for name in ("2025-06-16.json", "2025-06-19.json", "2025-06-20.json"):
        (first.folder / DAYS_DIR / name).unlink()

    again = run_simulation(cfg, resume=True, workers=3)

    assert (again.days_run, again.days_skipped) == (3, 4)
    assert _day_files(again.folder) == before
    log = [json.loads(x) for x in (first.folder / LOG_FILE).read_text("utf-8").splitlines()]
    assert [(r["day"][-2:], r["status"]) for r in log[-7:]] == [
        ("15", "skipped"),
        ("16", "done"),
        ("17", "skipped"),
        ("18", "skipped"),
        ("19", "done"),
        ("20", "done"),
        ("21", "skipped"),
    ]


def _store_emails(package: Path) -> list[EmailInput]:
    """Read emails on three days, each about another PO line open then (synthetic)."""
    from steps.s02_delay_event.llm_v3 import V3Reading

    out = []
    for k, day in enumerate((date(2025, 6, 15), date(2025, 6, 16), date(2025, 6, 18))):
        with duckdb.connect() as con:
            a, s, n, r, item, qty = con.execute(
                "SELECT a, s, n, r, item, qty FROM read_parquet(?) "
                "WHERE d_order <= ? AND (d_received IS NULL OR d_received >= ?) "
                "ORDER BY d_order, a, n, r LIMIT 1 OFFSET ?",
                [str(package / cs.CONTRACT_DIR / cs.PO_LINES.file), day - timedelta(7), day, k],
            ).fetchone()
        reading = V3Reading.model_validate(
            {
                "event_type": "new_delivery_date",
                "sender_role": "supplier",
                "affects_delivery": True,
                "reason_category": "production_capacity",
                "reason_summary": "synthetic",
                "order_numbers": [n],
                "supplier_refs": [],
                "lines": [
                    {"order_number": n, "item_code": item, "quantity": qty,
                     "new_date": "2025-07-20", "date_kind": "arrival"}
                ],
                "proposed_date": None,
                "confidence": "high",
            }
        )  # fmt: skip
        sender = f"supplier{k}.example.test"
        body = f"Ordine {n}: nuova data 20/07/2025"
        out.append(
            EmailInput(
                f"synthetic-email-1{k}", at(day), f"t{k}", "", sender, sender, "Ritardo", body,
                reading,
            )
        )  # fmt: skip
    return out


def test_store_days_equal_a_fresh_package_each_day(package: Path, tmp_path: Path) -> None:
    """The store source keeps the open package (reloads delay_events) and the linking index
    over the days: every day file equals the former way, a new index and a new ContractData
    each day."""
    from innova_agent.nightly.simulate import day_record, digest_record
    from innova_agent.pipeline.run import run_daily_triage
    from steps.s03_po_line.package_events import write_delay_events
    from steps.shared.data.contract_data import ContractData

    reader = InMemoryEventInputs([_store_email(package), *_store_emails(package)])
    end = date(2025, 6, 19)
    cfg = _cfg(package, tmp_path / "sims", end=end, source="store", extract=STORE_EXTRACT)
    out = run_simulation(cfg, events_reader=reader, workers=1)

    work = tmp_path / "former"
    shutil.copytree(package / cs.CONTRACT_DIR, work / cs.CONTRACT_DIR)
    day = START
    while day <= end:
        step = write_delay_events(work, reader, STORE_EXTRACT, day)
        with ContractData(work) as data:
            run = run_daily_triage(data, day, FAST)
        name = f"{day.isoformat()}.json"
        want_day = json.loads(json.dumps(day_record(out.sim_id, run, step), default=str))
        want_digest = digest_record(out.sim_id, run)
        assert json.loads((out.folder / DAYS_DIR / name).read_text("utf-8")) == want_day, name
        assert json.loads((out.folder / DIGESTS_DIR / name).read_text("utf-8")) == want_digest
        day += timedelta(days=1)
    events = [
        json.loads(p.read_text("utf-8"))["events_step"]["delay_events"]
        for p in sorted((out.folder / DAYS_DIR).glob("*.json"))
    ]
    assert events == [1, 3, 3, 4, 4]  # the table grows over the days


def test_parallel_store_source_equals_serial(package: Path, tmp_path: Path) -> None:
    reader = InMemoryEventInputs([_store_email(package), *_store_emails(package)])
    cfg = _cfg(package, tmp_path / "serial", source="store", extract=STORE_EXTRACT)
    serial = run_simulation(cfg, events_reader=reader, workers=1)
    parallel = run_simulation(
        replace(cfg, root=tmp_path / "parallel"), events_reader=reader, workers=2
    )

    assert _run_files(parallel.folder) == _run_files(serial.folder)
    assert not (parallel.folder / WORK_DIR).exists()


class _BrokenReader:
    """An `EventInputs` that fails on every day (picklable, so a worker can take it)."""

    def emails(self, as_of: date) -> list[EmailInput]:
        raise EventsError("broken reader")


def test_a_worker_error_is_logged_and_raised(package: Path, tmp_path: Path) -> None:
    cfg = _cfg(package, tmp_path, source="store", extract=STORE_EXTRACT)

    with pytest.raises(EventsError, match="broken reader"):
        run_simulation(cfg, events_reader=_BrokenReader(), workers=2)

    [folder] = tmp_path.iterdir()
    log = [json.loads(x) for x in (folder / LOG_FILE).read_text("utf-8").splitlines()]
    assert log == [{"status": "failed", "error": "EventsError: broken reader"}]
    assert not list(folder.glob(f"{DAYS_DIR}/*.json"))
    assert not (folder / WORK_DIR).exists()


@pytest.mark.parametrize(
    ("n_days", "workers", "sizes"),
    [(1, 4, [1]), (3, 1, [3]), (8, 3, [3, 3, 2]), (30, 2, [7, 7, 7, 7, 2]), (5, 8, [1] * 5)],
)
def test_chunks_keep_day_order(n_days: int, workers: int, sizes: list[int]) -> None:
    days = [START + timedelta(days=i) for i in range(n_days)]
    chunks = _chunks(days, workers)
    assert [len(c) for c in chunks] == sizes
    assert [d for c in chunks for d in c] == days


@pytest.mark.parametrize(
    ("setting", "cpus", "expected"),
    [("0", 12, 4), ("0", 2, 1), ("0", None, 1), ("0", 3, 2), ("6", 12, 6), ("", 8, 4)],
)
def test_default_workers(
    setting: str, cpus: int | None, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from innova_agent.config import get_settings

    monkeypatch.setenv("SIM_WORKERS", setting) if setting else monkeypatch.delenv(
        "SIM_WORKERS", raising=False
    )
    monkeypatch.setattr("os.cpu_count", lambda: cpus)
    get_settings.cache_clear()
    try:
        assert default_workers() == expected
    finally:
        get_settings.cache_clear()


def test_cli_takes_workers(
    package: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["simulate", "--package", str(package), "--from", "2025-06-15", "--to", "2025-06-17"]
    assert cli.main([*args, "--root", str(tmp_path / "a"), "--workers", "2"]) == 0
    assert cli.main([*args, "--root", str(tmp_path / "b"), "--workers", "1"]) == 0
    assert cli.main([*args, "--root", str(tmp_path / "c"), "--workers", "0"]) == 1
    assert "--workers" in capsys.readouterr().err
    a, b = (next((tmp_path / x).iterdir()) for x in "ab")
    assert _run_files(a) == _run_files(b)
