"""The nightly wired to our own stores (docs/reference/nightly.md, "Stores"): the settings, the
originals check, the run catalog, extract with `readings: v2` and a `source: store` night.
Everything is off by default. Temp folders, the synthetic package and `example.test` senders
only."""

import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow.parquet as pq
import pytest
import yaml

from innova_agent import cli
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedExtractor
from innova_agent.nightly import runner
from innova_agent.nightly.runner import run_nightly
from steps.s01_email_in.export import run_export
from steps.s01_email_in.mail_store import MailStore, email_id_for, thread_key
from steps.s01_email_in.mailbox import parse_message
from steps.s02_delay_event.llm_v3 import V3Reading
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.delay_events import EmailInput
from steps.s03_po_line.package_events import InMemoryEventInputs, write_delay_events
from steps.s03_po_line.store_inputs import LazyStoreEventInputs
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import NightlyConfig, NightlyConfigError, load_config
from steps.shared.stores import originals
from steps.shared.workdays import ROME
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    OpenLine,
    at,
    build_erp_source,
    by_subject,
    export_section,
    line,
    mail_bytes,
    open_po_line,
    reading,
    write_mbox,
)

KEY = {"provider": "fake", "model": "fake-model", "prompt_version": "v3"}
AS_OF = date(2025, 6, 16)


def _write(tmp_path: Path, raw: dict[str, Any]) -> Path:
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _raw(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "output_root": "out",
        "extract": {
            "mailbox": {"kind": "mbox", "path": write_mbox(tmp_path / "in.mbox", []).name},
            "own_domains": [OWN_DOMAIN],
        },
    }
    for name, value in extra.items():
        if name == "readings":
            raw["extract"]["readings"] = value
        else:
            raw[name] = value
    return raw


# ---- W1 settings ---------------------------------------------------------------------------------
STORE = {"source": "store", "reading_key": KEY}
CASES: list[tuple[str, dict[str, Any], str | None]] = [
    ("default: all off", {}, None),
    ("v2 with a root", {"readings": "v2", "stores": {"root": "s"}}, None),
    ("a root alone (catalog only)", {"stores": {"root": "s"}}, None),
    ("v2 without a root", {"readings": "v2"}, "extract.readings v2 needs stores.root"),
    ("store with legacy readings", {"stores": {"root": "s"}, "delay_events": STORE}, "readings v2"),
    (
        "store without a key",
        {"readings": "v2", "stores": {"root": "s"}, "delay_events": {"source": "store"}},
        "reading_key",
    ),
    ("store complete", {"readings": "v2", "stores": {"root": "s"}, "delay_events": STORE}, None),
    (
        "an empty key part",
        {
            "readings": "v2",
            "stores": {"root": "s"},
            "delay_events": {"source": "store", "reading_key": {**KEY, "model": ""}},
        },
        "model",
    ),
    ("unknown readings value", {"readings": "v3"}, "readings"),
    ("unknown stores key", {"stores": {"root": "s", "mail": "m.duckdb"}}, "stores.mail"),
]


@pytest.mark.parametrize(("extra", "error"), [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_store_settings_are_validated(
    tmp_path: Path, extra: dict[str, Any], error: str | None
) -> None:
    path = _write(tmp_path, _raw(tmp_path, **extra))
    if error is None:
        load_config(path)
        return
    with pytest.raises(NightlyConfigError, match=error):
        load_config(path)


def test_defaults_leave_every_store_off(tmp_path: Path) -> None:
    cfg = load_config(_write(tmp_path, _raw(tmp_path)))
    assert cfg.extract is not None and cfg.extract.readings == "legacy"
    assert cfg.stores.root is None and cfg.stores.catalog is None and cfg.stores.mail is None
    assert cfg.originals_registry is None and cfg.delay_events.reading_key is None


def test_store_paths_resolve_against_the_config_folder(tmp_path: Path) -> None:
    raw = _raw(tmp_path, stores={"root": "stores"}, originals_registry="orig/REGISTRY.json")
    cfg = load_config(_write(tmp_path, raw))
    root = tmp_path.resolve() / "stores"
    assert (cfg.stores.mail, cfg.stores.readings, cfg.stores.catalog) == (
        root / "mail.duckdb",
        root / "readings.duckdb",
        root / "catalog.duckdb",
    )
    assert cfg.originals_registry == tmp_path.resolve() / "orig" / "REGISTRY.json"


# ---- a synthetic night -----------------------------------------------------------------------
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


def _mails(po: OpenLine) -> list[FakeMail]:
    order = f"{po.a[2:]}/{po.n}"
    return [
        FakeMail(
            "<m1@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Ritardo ordine",
            f"Ordine {order}, {po.item}, {po.qty:.0f} pz.: nuova data 10/07/2025.",
            at(AS_OF - timedelta(days=2)),
        ),
        FakeMail(
            "<m2@supplier-b.example.test>",
            "sales@supplier-b.example.test",
            "Grazie",
            "Ricevuto, grazie.",
            at(AS_OF - timedelta(days=1)),
        ),
        FakeMail(
            "<m3@innova.example>",
            f"buyer@{OWN_DOMAIN}",
            "Sollecito",
            "Quando arriva?",
            at(AS_OF - timedelta(days=3)),
        ),
        FakeMail(  # after as_of: read on its own night
            "<m4@supplier-a.example.test>",
            "sales@supplier-a.example.test",
            "Futuro",
            f"Ordine {order}: nuova data 20/07/2025.",
            at(AS_OF + timedelta(days=1)),
        ),
    ]


def _readings(po: OpenLine) -> dict[str, dict[str, Any]]:
    order = f"{po.a[2:]}/{po.n}"
    return {
        "Ritardo ordine": reading(
            "new_delivery_date",
            [line(order_number=order, item_code=po.item, quantity=po.qty, new_date="2025-07-10")],
        ),
        "Grazie": reading("acknowledgement"),
        "Futuro": reading(
            "new_delivery_date",
            [line(order_number=order, item_code=po.item, new_date="2025-07-20")],
        ),
    }


def _provider(po: OpenLine) -> ScriptedExtractor:
    return ScriptedExtractor([by_subject(_readings(po))] * 20)


def _night_config(tmp_path: Path, source: Path, po: OpenLine, **extra: Any) -> NightlyConfig:
    raw = _raw(tmp_path, **extra)
    write_mbox(tmp_path / "in.mbox", _mails(po))
    raw["export"] = export_section(source, skip=("risk_scores",))
    return load_config(_write(tmp_path, raw))


def _contract_files(package: Path) -> dict[str, bytes]:
    root = package / cs.CONTRACT_DIR
    return {p.name: p.read_bytes() for p in sorted(root.iterdir()) if p.suffix == ".parquet"}


def _log(cfg: NightlyConfig) -> list[dict[str, Any]]:
    return [json.loads(x) for x in cfg.log_path.read_text("utf-8").splitlines()]


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(path), read_only=True) as con:
        return con.execute(sql).fetchall()


STORE_FILES = ("mail.duckdb", "readings.duckdb")


# ---- default and legacy: nothing changes -------------------------------------------------------
def test_the_default_night_is_the_night_of_before(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = load_config(_write(tmp_path, {**_raw(tmp_path), "output_root": "out"}))
    write_mbox(tmp_path / "in.mbox", _mails(po))
    cfg = cfg.model_copy(update={"export": _night_config(tmp_path, source, po).export})

    outcome = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert outcome.ok and outcome.package is not None and outcome.catalog_error is None
    assert cfg.export is not None
    reference = tmp_path / "reference"
    run_export(cfg.export, reference, AS_OF)
    assert _contract_files(outcome.package) == _contract_files(reference)
    assert [r["step"] for r in _log(cfg)] == ["package", "extract", "analytics", "swap", "run"]
    assert cfg.store_path.is_file()  # the legacy extraction store, as before
    assert outcome.steps["extract"]["read_ok"] == 2
    assert not any(p.name.endswith(".duckdb") for p in tmp_path.glob("**/stores/*"))


def test_legacy_readings_with_a_stores_root_write_only_the_catalog(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = _night_config(tmp_path, source, po, stores={"root": "stores"})

    outcome = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert outcome.ok, outcome.error
    root = tmp_path.resolve() / "stores"
    assert sorted(p.name for p in root.glob("*.duckdb")) == ["catalog.duckdb"]
    assert _rows(cfg.store_path, "SELECT count(*) FROM extract_runs WHERE status = 'ok'") == [(2,)]


# ---- W2 originals ------------------------------------------------------------------------------
def _change(original_file: Path) -> None:
    original_file.write_bytes(b"shorter")


def _remove(original_file: Path) -> None:
    original_file.unlink()


def _same_size(original_file: Path) -> None:
    data = bytearray(original_file.read_bytes())
    data[0] ^= 1
    original_file.write_bytes(bytes(data))


ORIGINAL_PROBLEMS = [
    ("changed size", _change, "mismatch_size 1"),
    ("changed content, same size", _same_size, "mismatch_sha256 1"),
    ("missing", _remove, "missing 1"),
]


@pytest.mark.parametrize(
    ("damage", "expected"),
    [c[1:] for c in ORIGINAL_PROBLEMS],
    ids=[c[0] for c in ORIGINAL_PROBLEMS],
)
def test_a_changed_original_fails_the_night_before_anything_is_read(
    source: Path, po: OpenLine, tmp_path: Path, damage: Any, expected: str
) -> None:
    secret = tmp_path / "originals" / "export_supplier_names.parquet"
    secret.parent.mkdir()
    secret.write_bytes(b"synthetic original, 32 bytes ok.")
    registry = tmp_path / "originals" / "REGISTRY.json"
    originals.register(registry, [secret])
    cfg = _night_config(
        tmp_path,
        source,
        po,
        readings="v2",
        stores={"root": "stores"},
        originals_registry="originals/REGISTRY.json",
    )
    assert run_nightly(cfg, ("export",), AS_OF).ok
    before = os.readlink(cfg.current)
    damage(secret)

    outcome = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert not outcome.ok and outcome.failed_step == "originals"
    assert outcome.error == f"OriginalsError: 1 of 1 originals changed: {expected}"
    assert os.readlink(cfg.current) == before
    assert sorted(p.name for p in cfg.packages_dir.iterdir()) == [Path(before).name]
    root = tmp_path.resolve() / "stores"
    assert not any((root / name).exists() for name in STORE_FILES)  # extract never ran
    last = _log(cfg)[-2:]
    assert [(r["step"], r["status"]) for r in last] == [("originals", "failed"), ("run", "failed")]
    text = cfg.log_path.read_text("utf-8")
    assert secret.name not in text and "originals" in text
    runs = _rows(root / "catalog.duckdb", "SELECT status FROM runs ORDER BY finished_at")
    assert runs == [("ok",), ("failed",)]


def test_a_missing_registry_fails_the_night(source: Path, po: OpenLine, tmp_path: Path) -> None:
    cfg = _night_config(tmp_path, source, po, originals_registry="nowhere/REGISTRY.json")

    outcome = run_nightly(cfg, ("export",), AS_OF)

    assert not outcome.ok and outcome.failed_step == "originals"
    assert outcome.error is not None and "does not exist" in outcome.error
    assert not cfg.current.exists()


# ---- W3 catalog --------------------------------------------------------------------------------
def test_an_ok_night_is_recorded_in_the_catalog(source: Path, po: OpenLine, tmp_path: Path) -> None:
    kept = tmp_path / "originals" / "a.parquet"
    kept.parent.mkdir()
    kept.write_bytes(b"synthetic")
    originals.register(tmp_path / "originals" / "REGISTRY.json", [kept])
    cfg = _night_config(
        tmp_path,
        source,
        po,
        stores={"root": "stores"},
        originals_registry="originals/REGISTRY.json",
    )

    outcome = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert outcome.ok and outcome.catalog_error is None
    catalog = tmp_path.resolve() / "stores" / "catalog.duckdb"
    [run] = _rows(catalog, "SELECT run_id, kind, status, as_of, config_hash FROM runs")
    assert run[:4] == (outcome.run_id, "nightly", "ok", AS_OF)
    assert run[4] == runner.config_hash(cfg)
    steps = _rows(catalog, "SELECT step, status, counts_json FROM run_steps ORDER BY recorded_at")
    assert [(s[0], s[1]) for s in steps] == [
        (r["step"], r["status"]) for r in _log(cfg) if r["step"] != "run"
    ]
    assert json.loads(dict((s[0], s[2]) for s in steps)["extract"])["read_ok"] == 2
    inputs = _rows(catalog, "SELECT path, bytes, class FROM run_inputs")
    assert inputs == [(str(kept.resolve()), 9, "original")]


def test_a_failed_night_is_recorded_in_the_catalog(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    class Broken:
        def emails(self, as_of: date) -> Iterable[EmailInput]:
            raise RuntimeError("cannot open")

    cfg = _night_config(
        tmp_path,
        source,
        po,
        readings="v2",
        stores={"root": "stores"},
        delay_events={"source": "store", "reading_key": KEY},
    )

    outcome = run_nightly(cfg, ("export",), AS_OF, events_reader=Broken())

    assert not outcome.ok and outcome.failed_step == "events"
    catalog = tmp_path.resolve() / "stores" / "catalog.duckdb"
    assert _rows(catalog, "SELECT run_id, status FROM runs") == [(outcome.run_id, "failed")]
    assert _rows(catalog, "SELECT step, status FROM run_steps ORDER BY recorded_at") == [
        ("package", "ok"),
        ("events", "failed"),
    ]


@pytest.mark.parametrize("ok", [True, False], ids=["ok night", "failed night"])
def test_a_catalog_that_cannot_be_written_never_hides_the_outcome(
    source: Path, po: OpenLine, tmp_path: Path, ok: bool
) -> None:
    cfg = _night_config(tmp_path, source, po, stores={"root": "stores"})
    (tmp_path / "stores" / "catalog.duckdb").mkdir(parents=True)  # a folder: cannot be opened
    steps = ("export",) if ok else ("export", "extract")
    broken = ScriptedExtractor([RuntimeError("down")] * 5)

    outcome = run_nightly(cfg, steps, AS_OF, extractor=None if ok else broken)

    assert outcome.ok is ok
    assert outcome.catalog_error is not None
    if not ok:
        assert outcome.failed_step == "extract"
        assert outcome.error is not None and outcome.error.startswith("ExtractError")
    catalog = [r for r in _log(cfg) if r["step"] == "catalog"]
    assert len(catalog) == 1 and catalog[0]["status"] == "failed"
    assert _log(cfg)[-1]["step"] == "run"


# ---- W4 extract with readings: v2 ------------------------------------------------------------
def test_extract_v2_fills_the_mail_and_readings_stores_and_reads_nothing_twice(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = _night_config(tmp_path, source, po, readings="v2", stores={"root": "stores"})
    assert cfg.extract is not None and cfg.stores.mail and cfg.stores.readings

    first = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert first.ok, first.error
    counts = first.steps["extract"]
    assert (counts["read_ok"], counts["own_domain"], counts["after_as_of"]) == (2, 1, 1)
    assert (counts["mail_added"], counts["mail_deferred_after_as_of"]) == (3, 1)
    assert not cfg.store_path.exists()  # the legacy store is not written with v2
    key = ReadingKey("fake", cfg.extract.model, "v3")
    with ReadingsStore.read_only(cfg.stores.readings) as readings:
        latest = readings.latest(key)
        assert sorted(r["message_id"] for r in latest) == sorted(
            email_id_for(f"<m{n}@supplier-{c}.example.test>") for n, c in ((1, "a"), (2, "b"))
        )
        assert {r["run_id"] for r in latest} == {first.run_id}
        [stored] = [r for r in latest if r["n_lines"]]
        [cleaned] = readings.lines(key, stored["message_id"])
        assert cleaned["item"] == po.item and cleaned["new_date"] == date(2025, 7, 10)
        assert readings.done_ids(ReadingKey("fake", "other-model", "v3")) == set()
    with MailStore.read_only(cfg.stores.mail) as mail:
        assert mail.counts()["messages"] == 3
        assert all("@" not in t for t in mail.email_ids().values())

    later = AS_OF + timedelta(days=1)
    second = run_nightly(cfg, ("export", "extract"), later, extractor=_provider(po))

    assert second.ok, second.error
    again = second.steps["extract"]
    assert (again["read_ok"], again["already_done"]) == (1, 2)  # only the new day's email
    assert (again["mail_added"], again["mail_known"]) == (1, 3)
    with ReadingsStore.read_only(cfg.stores.readings) as readings:
        assert readings.counts()["reading_runs"] == 3


def test_extract_v2_keeps_messages_that_share_a_message_id(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    # the supplier system reuses one Message-ID for two messages; a true duplicate copy too
    mails = _mails(po)
    shared = replace(mails[1], message_id=mails[0].message_id)
    cfg = _night_config(tmp_path, source, po, readings="v2", stores={"root": "stores"})
    write_mbox(tmp_path / "in.mbox", [mails[0], shared, *mails[2:], mails[0]])
    assert cfg.stores.mail is not None and cfg.stores.readings is not None

    first = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))

    assert first.ok, first.error
    counts = first.steps["extract"]
    assert (counts["read_ok"], counts["mail_added"]) == (2, 3)  # as with distinct ids
    msg = parse_message(mail_bytes(shared))
    with MailStore.read_only(cfg.stores.mail) as mail:
        later_id = mail.stored_id(msg)
        assert later_id is not None and later_id != email_id_for(mails[0].message_id)
    key = ReadingKey("fake", "qwen2.5:14b", "v3")
    with ReadingsStore.read_only(cfg.stores.readings) as readings:
        ids = {r["message_id"] for r in readings.latest(key)}
    assert ids == {email_id_for(mails[0].message_id), later_id}

    second = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po))
    again = second.steps["extract"]
    assert (again["already_done"], again.get("read_ok", 0), again.get("mail_added", 0)) == (2, 0, 0)


def test_extract_v2_keys_the_readings_of_imported_mail_by_its_export_id(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    cfg = _night_config(tmp_path, source, po, readings="v2", stores={"root": "stores"})
    assert cfg.stores.mail is not None and cfg.stores.readings is not None
    first = _mails(po)[0]
    with MailStore(cfg.stores.mail) as mail:  # as readings-import leaves it
        mail.add(
            parse_message(mail_bytes(first)), "import", email_id="1001", source="t", source_id="1"
        )

    assert run_nightly(cfg, ("export", "extract"), AS_OF, extractor=_provider(po)).ok

    with ReadingsStore.read_only(cfg.stores.readings) as readings:
        ids = {r["message_id"] for r in readings.latest(ReadingKey("fake", "qwen2.5:14b", "v3"))}
    assert "1001" in ids and email_id_for(first.message_id) not in ids


# ---- W5 a full store night through the CLI ---------------------------------------------------
def test_a_store_night_publishes_the_in_memory_builders_delay_events(
    source: Path, po: OpenLine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = {"provider": "fake", "model": "qwen2.5:14b", "prompt_version": "v3"}
    raw = _raw(
        tmp_path,
        readings="v2",
        stores={"root": "stores"},
        delay_events={"source": "store", "reading_key": key},
    )
    write_mbox(tmp_path / "in.mbox", _mails(po))
    raw["export"] = export_section(source, skip=("risk_scores", "delay_events"))
    path = _write(tmp_path, raw)
    monkeypatch.setattr(runner, "build_extractor", lambda _cfg: _provider(po))

    code = cli.main(
        ["nightly", "--config", str(path), "--steps", "export,extract", "--as-of", str(AS_OF)]
    )

    assert code == 0
    cfg = load_config(path)
    published = pq.read_table(cfg.current / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).to_pylist()
    assert len(published) == 1
    # the same emails, built by hand for the in-memory reader
    texts = _readings(po)
    expected = []
    for fake in _mails(po):
        msg = parse_message(mail_bytes(fake))
        assert msg.sent_at is not None
        if msg.sent_at.astimezone(ROME).date() > AS_OF:
            continue
        read = msg.sender_domain != OWN_DOMAIN
        model = V3Reading.model_validate(texts[msg.subject]) if read else None
        expected.append(
            EmailInput(
                email_id=email_id_for(msg.message_id),
                sent_at=msg.sent_at.astimezone(ROME),
                thread_id=thread_key(msg.thread_id),
                in_reply_to="",
                sender_key=msg.sender_key,
                sender_domain=msg.sender_domain,
                subject=msg.subject,
                body=msg.body,
                reading=model,
                line_nos=tuple(range(1, len(model.lines) + 1)) if model else None,
            )
        )
    expected.sort(key=lambda e: e.sent_at)
    package = tmp_path / "memory"
    shutil.copytree(cfg.current / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    assert cfg.extract is not None
    write_delay_events(package, InMemoryEventInputs(expected), cfg.extract, AS_OF)
    assert pq.read_table(package / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file).to_pylist() == published
    assert [r["step"] for r in _log(cfg)] == [
        "package", "extract", "events", "analytics", "swap", "run",
    ]  # fmt: skip


def test_a_wrong_reading_key_fails_the_night_and_keeps_current(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    own = {"provider": "fake", "model": "qwen2.5:14b", "prompt_version": "v3"}
    wrong = {**own, "model": "altro-modello"}

    def night(key: dict[str, str], as_of: date) -> tuple[NightlyConfig, runner.RunOutcome]:
        cfg = _night_config(
            tmp_path,
            source,
            po,
            readings="v2",
            stores={"root": "stores"},
            delay_events={"source": "store", "reading_key": key},
        )
        assert cfg.stores.mail is not None and cfg.stores.readings is not None
        reader = LazyStoreEventInputs(cfg.stores.mail, cfg.stores.readings, ReadingKey(**key))
        try:
            return cfg, run_nightly(
                cfg, ("export", "extract"), as_of, extractor=_provider(po), events_reader=reader
            )
        finally:
            reader.close()

    cfg, first = night(own, AS_OF)
    assert first.ok, first.error
    assert first.steps["events"]["readings_for_key"] == 2
    assert first.steps["events"]["extract_key_differs"] == 0
    before = os.readlink(cfg.current)
    published = _contract_files(cfg.current)

    cfg, second = night(wrong, AS_OF + timedelta(days=1))

    assert not second.ok and second.failed_step == "events"
    assert second.error == (
        "EventsError: no reading under delay_events.reading_key; the store holds 1 other key(s)"
    )
    assert os.readlink(cfg.current) == before and _contract_files(cfg.current) == published
    assert sorted(p.name for p in cfg.packages_dir.iterdir()) == [Path(before).name]
    record = next(r for r in reversed(_log(cfg)) if r["step"] == "events")
    assert record["status"] == "failed" and "altro-modello" not in json.dumps(record)


def test_a_store_night_without_stores_fails_loudly(
    source: Path, po: OpenLine, tmp_path: Path
) -> None:
    raw = _raw(
        tmp_path,
        readings="v2",
        stores={"root": "stores"},
        delay_events={"source": "store", "reading_key": KEY},
    )
    raw["export"] = export_section(source, skip=("risk_scores",))
    path = _write(tmp_path, raw)

    assert cli.main(["nightly", "--config", str(path), "--steps", "export"]) == 1

    cfg = load_config(path)
    record = next(r for r in _log(cfg) if r["step"] == "events")
    assert record["status"] == "failed" and "no mail store under stores.root" in record["error"]
    assert not cfg.current.exists()
