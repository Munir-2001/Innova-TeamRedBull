"""`innova-agent readings-import` (plan T13): the link replay's stand-in readings and emails,
imported into temp mail and readings stores, give through `StoreEventInputs` the same
`delay_events` as the replay's in-memory path; no address reaches a store; a second import of
the same file and run is refused; a dry run writes nothing; the output holds counts only."""

from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest

from innova_agent.cli import main
from innova_agent.nightly.link_replay import load_emails, load_readings, load_replay_config
from steps.s01_email_in.mail_store import MailStore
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


def _import(inputs: dict[str, Path], *extra: str) -> int:
    return main(
        [
            "readings-import",
            "--readings", str(inputs["readings"]),
            "--run-id", RUN,
            "--emails", str(inputs["emails"]),
            "--config", str(inputs["config"]),
            "--mail-store", str(inputs["mail"]),
            "--readings-store", str(inputs["store"]),
            "--provider", KEY.provider,
            "--model", KEY.model,
            "--prompt-version", KEY.prompt_version,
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
