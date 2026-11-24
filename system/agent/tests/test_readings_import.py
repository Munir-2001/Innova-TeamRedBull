"""`innova-agent readings-import` (plan T13): the link replay's stand-in readings and emails,
imported into temp mail and readings stores, give through `StoreEventInputs` the same
`delay_events` as the replay's in-memory path; no address reaches a store; a second import of
the same file, run and key is refused, a retry under another key is not; an export id that names
two messages, or mail a nightly run stored first, refuses the import before anything is written;
a dry run writes nothing; the output holds counts only."""

from datetime import UTC, date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from innova_agent.cli import main
from innova_agent.nightly.link_replay import load_emails, load_readings, load_replay_config
from innova_agent.nightly.readings_import import batch_id_of, file_sha256
from steps.s01_email_in.mail_store import MailStore
from steps.s01_email_in.mailbox import MailMessage
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.delay_events import build_delay_events
from steps.s03_po_line.link import PackageIndex
from steps.s03_po_line.store_inputs import StoreEventInputs
from tests.test_link_replay import (
    CONFIG,
    E_ERROR,
    E_LATE,
    E_THREAD,
    RUN,
    SECRETS,
    write_emails,
    write_package,
    write_readings,
)

KEY = ReadingKey("silver", "synthetic-model", "v3")
OTHER_KEY = ReadingKey("silver", "synthetic-model", "v3-corrected")
E_NEW = 9731010  # an export row of this file only
MID = f"<msg-{E_LATE}@fornitore-7310.example>"
OTHER_MID = "<msg-altro@fornitore-7310.example>"
SENT = datetime(2025, 5, 10, 9, tzinfo=UTC)
AS_OF = date(2025, 12, 31)  # after every stand-in email
ADDRESSES = ("ordini@", "acquisti@", "Fornitore <", "innova.example")


@pytest.fixture
def inputs(tmp_path: Path) -> dict[str, Path]:
    config = tmp_path / "nightly.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    return {
        "readings": write_readings(tmp_path / "email_llm_v3.duckdb"),
        "emails": write_emails(tmp_path / "emails.parquet"),
        "package": write_package(tmp_path / "data"),
        "config": config,
        "mail": tmp_path / "stores" / "mail.duckdb",
        "store": tmp_path / "stores" / "readings.duckdb",
    }


def _import(inputs: dict[str, Path], *extra: str, key: ReadingKey = KEY) -> int:
    return main(
        [
            "readings-import",
            "--readings", str(inputs["readings"]),
            "--run-id", RUN,
            "--emails", str(inputs["emails"]),
            "--config", str(inputs["config"]),
            "--mail-store", str(inputs["mail"]),
            "--readings-store", str(inputs["store"]),
            "--provider", key.provider,
            "--model", key.model,
            "--prompt-version", key.prompt_version,
            *extra,
        ]
    )  # fmt: skip


def _sorted(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: tuple(str(r[c]) for c in ("email_id", "line_no", "n", "r")))


def _counts(out: str) -> dict[str, int]:
    _, _, tail = out.strip().partition(": ")
    return {k: int(v) for k, v in (part.rsplit(" ", 1) for part in tail.split(", "))}


def test_imported_stores_give_the_replays_events(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs) == 0
    counts = _counts(capsys.readouterr().out)
    assert counts == {
        "emails": 8,
        "emails_skipped": 0,
        "emails_without_date": 0,
        "readings": 6,  # the error run and the other run are not imported
        "lines": 7,
        "readings_skipped": 0,
        "readings_skipped_no_dated_email": 0,
        "readings_skipped_already_read": 0,
        "errors": 1,
    }

    cfg = load_replay_config(inputs["config"])
    index = PackageIndex.load(inputs["package"], cfg.linking)
    readings = load_readings(inputs["readings"], RUN)
    emails, _ = load_emails(inputs["emails"], cfg.sender, readings.by_email, readings.line_nos)
    replay = build_delay_events(
        emails, index, cfg.linking, cfg.sender, own_domains=cfg.own_domains
    ).events

    with (
        MailStore.read_only(inputs["mail"]) as mail,
        ReadingsStore.read_only(inputs["store"]) as store,
    ):
        reader = StoreEventInputs(mail, store, KEY)
        stored = reader.emails(AS_OF)
        ours = build_delay_events(
            stored, index, cfg.linking, cfg.sender, own_domains=cfg.own_domains
        ).events
        assert reader.counts["emails"] == 8 and reader.counts["emails_read"] == 6
        assert reader.counts["replies_resolved"] == 1
        assert store.counts()["import_batches"] == 1

    assert len(replay) == 5
    assert _sorted(ours) == _sorted(replay)
    # the export's id is the key; the reply resolved to its parent's id
    by_id = {e.email_id: e for e in stored}
    assert str(E_LATE) in by_id and str(E_ERROR) in by_id
    assert by_id[str(E_THREAD)].in_reply_to == next(
        e.in_reply_to for e in emails if e.email_id == str(E_THREAD)
    )
    assert by_id[str(E_ERROR)].reading is None


def _all_text(path: Path) -> tuple[list[str], list[str]]:
    """Every column name and every text value of every table in a store file."""
    names: list[str] = []
    values: list[str] = []
    with duckdb.connect(str(path), read_only=True) as con:
        tables = [r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()]
        for table in tables:
            cur = con.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - names from the catalog
            names += [d[0] for d in cur.description or ()]
            values += [str(v) for row in cur.fetchall() for v in row if isinstance(v, str)]
    return names, values


def test_no_address_reaches_a_store(inputs: dict[str, Path], silver: None) -> None:
    assert _import(inputs) == 0
    for path in (inputs["mail"], inputs["store"]):
        names, values = _all_text(path)
        assert not {"from_", "to", "cc", "sender", "address"} & set(names)
        assert not [v for v in values if any(a in v for a in ADDRESSES)]


def test_a_second_import_is_refused(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs) == 0
    capsys.readouterr()
    with MailStore.read_only(inputs["mail"]) as mail:
        before = mail.counts()

    assert _import(inputs) == 1
    assert "already imported" in capsys.readouterr().err
    assert _import(inputs, "--dry-run") == 1  # a dry run sees the batch too

    with MailStore.read_only(inputs["mail"]) as mail:
        assert mail.counts() == before
    with ReadingsStore.read_only(inputs["store"]) as store:
        assert store.counts()["import_batches"] == 1
        assert store.counts()["reading_runs"] == 6


def test_dry_run_writes_nothing(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs, "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.startswith("dry run, nothing written: ")
    assert _counts(out)["readings"] == 6 and _counts(out)["lines"] == 7
    assert not inputs["mail"].parent.exists()


def test_output_holds_counts_only(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs) == 0
    out = capsys.readouterr()
    for secret in SECRETS:
        assert secret not in out.out and secret not in out.err


def test_laptop_refuses_the_unmarked_inputs(
    inputs: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs) == 2  # MACHINE=laptop: the inputs carry no synthetic marker
    assert "MACHINE=laptop" in capsys.readouterr().err
    assert not inputs["mail"].parent.exists()


def test_a_store_inside_the_repo_is_refused(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    inside = Path(__file__).resolve().parent / "readings-import-should-not-exist.duckdb"
    assert _import({**inputs, "store": inside}) == 1
    assert "outside the repo" in capsys.readouterr().err
    assert not inside.exists()
    assert not inputs["mail"].exists()


# ---- batch identity, export-id conflicts, mail stored by a night ---------------------------------
def _edited(inputs: dict[str, Path], name: str, *versions: dict[str, Any]) -> dict[str, Path]:
    """The inputs with an emails file where the E_LATE row is replaced by one row per version
    (its columns overridden); a version with its own `i` is another export row."""
    rows = pq.read_table(inputs["emails"]).to_pylist()
    [late] = [r for r in rows if r["i"] == E_LATE]
    rows = [r for r in rows if r["i"] != E_LATE] + [{**late, **v} for v in versions]
    path = inputs["emails"].with_name(name)
    pq.write_table(pa.Table.from_pylist(rows), path)
    return {**inputs, "emails": path}


def _night_adds(inputs: dict[str, Path], message_id: str) -> None:
    """One message stored the way a `readings: v2` night stores it."""
    msg = MailMessage(message_id, "thread-night", SENT, "fornitore-7310.example", "Ordine", "")
    with MailStore(inputs["mail"]) as mail:
        assert mail.add(msg, "night-1") is not None


def _hashes(inputs: dict[str, Path]) -> dict[str, str | None]:
    return {
        name: file_sha256(inputs[name]) if inputs[name].is_file() else None
        for name in ("mail", "store")
    }


def _no_values(text: str) -> bool:
    return not any(v in text for v in (*SECRETS, str(E_NEW), "msg-", "@", "altro"))


def _fail_batch(self: ReadingsStore, batch: dict[str, Any]) -> None:
    raise duckdb.IOException("synthetic: interrupted before the batch row")


@pytest.mark.parametrize(
    ("interrupted", "night", "second_key", "code", "batches", "keys"),
    [
        pytest.param(False, False, KEY, 1, 1, 1, id="same key: refused"),
        pytest.param(False, False, ReadingKey("other", KEY.model, "v3"), 0, 2, 2, id="provider"),
        pytest.param(False, False, ReadingKey("silver", "other-model", "v3"), 0, 2, 2, id="model"),
        pytest.param(False, False, OTHER_KEY, 0, 2, 2, id="prompt"),
        pytest.param(True, False, KEY, 0, 1, 1, id="interrupted, no batch row: resumes"),
        pytest.param(False, True, OTHER_KEY, 0, 2, 2, id="corrected key after a night"),
        pytest.param(True, True, KEY, 0, 1, 1, id="resumed after a night of other mail"),
    ],
)
def test_retry_under_another_key(
    inputs: dict[str, Path],
    silver: None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    interrupted: bool,
    night: bool,
    second_key: ReadingKey,
    code: int,
    batches: int,
    keys: int,
) -> None:
    with monkeypatch.context() as patch:
        if interrupted:
            patch.setattr(ReadingsStore, "insert_import_batch", _fail_batch)
        assert _import(inputs) == (1 if interrupted else 0)
    if night:
        _night_adds(inputs, OTHER_MID)  # mail the export does not hold
    capsys.readouterr()

    assert _import(inputs, key=second_key) == code
    out = capsys.readouterr()
    if code:
        assert "already imported under this key" in out.err and _no_values(out.err)
    else:
        counts = _counts(out.out)
        assert counts["emails"] == 0 and counts["emails_skipped"] == 8
        assert counts["readings"] == (0 if interrupted else 6)
    with ReadingsStore.read_only(inputs["store"]) as store:
        assert store.counts()["import_batches"] == batches
        assert store.counts()["reading_runs"] == 6 * keys
        assert set(store.key_counts()) == {KEY, second_key}
        batch_id = batch_id_of(file_sha256(inputs["readings"]), RUN, second_key)
        assert store.has_import_batch(batch_id)
    with MailStore.read_only(inputs["mail"]) as mail:
        assert mail.counts()["messages"] == 8 + night


NO_ID = {"message_id": None}
UNDATED = {"message_id": None, "date": None}
ROME_SUMMER = timezone(timedelta(hours=2))


@pytest.mark.parametrize(
    ("stored", "file", "refused"),
    [
        pytest.param({}, [{"message_id": OTHER_MID}], True, id="stored with another Message-ID"),
        pytest.param({}, [{}], False, id="same id and Message-ID: skipped"),
        pytest.param({}, [{"message_id": f"  {MID.strip('<>')} "}], False, id="angle brackets"),
        # normal_message_id keeps the case, as the store's own lookups do
        pytest.param({}, [{"message_id": MID.upper()}], True, id="case differs"),
        pytest.param(None, [{}, {}], False, id="twice in the file, same Message-ID"),
        pytest.param(None, [{}, {"message_id": OTHER_MID}], True, id="twice in the file, another"),
        pytest.param(NO_ID, [NO_ID], False, id="no Message-ID, same send time"),
        pytest.param(
            NO_ID,
            [{**NO_ID, "date": format_datetime(SENT.astimezone(ROME_SUMMER))}],
            False,
            id="no Message-ID, same instant in another zone",
        ),
        pytest.param(
            NO_ID,
            [{**NO_ID, "date": format_datetime(SENT + timedelta(hours=1))}],
            True,
            id="no Message-ID, another send time",
        ),
        pytest.param(UNDATED, [UNDATED], False, id="no Message-ID, both undated"),
        pytest.param(NO_ID, [UNDATED], True, id="no Message-ID, dated against undated"),
        pytest.param(NO_ID, [{}], True, id="no Message-ID against one"),
    ],
)
def test_export_id_conflicts(
    inputs: dict[str, Path],
    silver: None,
    capsys: pytest.CaptureFixture[str],
    stored: dict[str, Any] | None,
    file: list[dict[str, Any]],
    refused: bool,
) -> None:
    if stored is not None:
        assert _import(_edited(inputs, "first.parquet", stored)) == 0
    before = _hashes(inputs)
    capsys.readouterr()

    code = _import(_edited(inputs, "second.parquet", *file), key=OTHER_KEY)
    out = capsys.readouterr()
    if refused:
        assert code == 1
        assert "1 export ids already belong to other messages" in out.err
        assert _no_values(out.err) and not out.out
        assert _hashes(inputs) == before  # nothing written, no store created
    else:
        assert code == 0
        counts = _counts(out.out)
        assert counts["emails"] == (8 if stored is None else 0)
        assert counts["emails_skipped"] == (len(file) - 1 if stored is None else 8)
        with MailStore.read_only(inputs["mail"]) as mail:
            assert mail.counts()["messages"] == 8


def test_import_after_a_v2_night_is_refused(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    _night_adds(inputs, MID)
    before = _hashes(inputs)

    assert _import(inputs) == 1
    err = capsys.readouterr().err
    assert (
        "the mail store already holds 1 of these messages from a nightly run; "
        "the import must come first"
    ) in err
    assert _no_values(err)
    assert _hashes(inputs) == before and before["store"] is None
    with MailStore.read_only(inputs["mail"]) as mail:
        assert mail.counts()["messages"] == 1
        assert list(mail.message_ids_by_email_id().values()) == [MID.strip("<>")]


def test_shared_message_ids_inside_the_export_are_kept(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    shared = _edited(inputs, "shared.parquet", {}, {"i": E_NEW})
    assert _import(shared) == 0
    assert _counts(capsys.readouterr().out)["emails"] == 9
    with MailStore.read_only(inputs["mail"]) as mail:
        by_id = mail.message_ids_by_email_id()
    assert by_id[str(E_LATE)] == by_id[str(E_NEW)] == MID.strip("<>")


def test_dry_run_reports_conflicts_and_writes_nothing(
    inputs: dict[str, Path], silver: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _import(inputs) == 0
    _night_adds(inputs, OTHER_MID)
    before = _hashes(inputs)
    capsys.readouterr()
    # E_LATE now names another message; the new row's message is the one the night stored
    clash = _edited(
        inputs,
        "clash.parquet",
        {"message_id": "<msg-nuovo@fornitore-7310.example>"},
        {"i": E_NEW, "message_id": OTHER_MID},
    )

    assert _import(clash, "--dry-run", key=OTHER_KEY) == 1  # refused as the real run is
    out = capsys.readouterr()
    assert out.out.startswith("dry run, nothing written: ")
    counts = _counts(out.out)
    assert counts["emails_conflicting_id"] == 1
    assert counts["emails_already_stored_by_nightly"] == 1
    assert counts["emails"] == 1 and counts["emails_skipped"] == 8
    assert "1 export ids already belong to other messages" in out.err
    assert "holds 1 of these messages from a nightly run" in out.err
    assert _no_values(out.out) and _no_values(out.err)
    assert _hashes(inputs) == before

    assert _import(clash, key=OTHER_KEY) == 1
    assert not capsys.readouterr().out
    assert _hashes(inputs) == before
