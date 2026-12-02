"""Connections: the secret box, the ERP settings and URL, the probe, the schedule, the table map
and the export job (against the test Postgres playing the ERP; no SQL Server needed).

The "ERP" is a schema of the test database filled with the generated test fixtures (synthetic,
invented codes); the exported package is real-marked only because the job always writes real
packages, and lives in a pytest temp folder."""

import os
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from innova_agent.config import Settings
from innova_agent.connections import crypto, export_job
from innova_agent.connections.erp import (
    ErpConfig,
    Schedule,
    build_url,
    error_class,
    probe_connection,
)
from innova_agent.connections.schedule import is_due, last_slot
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from steps.s01_email_in import raw_build
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from tests.test_raw_build import world

ROME_NOON = datetime(2026, 11, 27, 11, 30, tzinfo=UTC)  # 12:30 in Rome


# ---- the secret box --------------------------------------------------------------------------
def test_secrets_round_trip_and_never_appear_in_the_token() -> None:
    box = crypto.SecretBox(Fernet.generate_key().decode())
    token = box.seal({"password": "pw-plain-text"})
    assert b"pw-plain-text" not in token
    assert box.open(token) == {"password": "pw-plain-text"}
    assert box.open(None) == {}


def test_no_key_means_not_configured_and_a_wrong_key_unreadable() -> None:
    assert not crypto.configured(Settings(connections_key=""))  # type: ignore[arg-type]
    with pytest.raises(crypto.NotConfigured):
        crypto.box_for(Settings(connections_key="  "))  # type: ignore[arg-type]
    with pytest.raises(crypto.NotConfigured):
        crypto.SecretBox("not-a-fernet-key")
    token = crypto.SecretBox(Fernet.generate_key().decode()).seal({"a": "b"})
    with pytest.raises(crypto.SecretUnreadable):
        crypto.SecretBox(Fernet.generate_key().decode()).open(token)


# ---- settings and URL ------------------------------------------------------------------------
def test_the_url_follows_the_engine_and_tls() -> None:
    mssql = build_url(ErpConfig(host="erp.example.test", database="db", username="ro"), "pw")
    assert mssql.drivername == "mssql+pymssql" and mssql.port == 1433
    assert "pw" not in mssql.render_as_string(hide_password=True)
    tls = build_url(
        ErpConfig(engine="postgresql", host="h.example.test", database="d", username="u", tls=True),
        None,
    )
    assert tls.drivername == "postgresql+psycopg" and tls.port == 5432
    assert tls.query["sslmode"] == "require" and tls.password is None
    assert (
        build_url(ErpConfig(host="h", database="d", username="u", tls=True), None).query[
            "encryption"
        ]
        == "require"
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"host": "bad host; drop"},
        {"database": "db'--"},
        {"port": 70000},
        {"engine": "oracle"},
        {"unknown": 1},
    ],
)
def test_bad_settings_are_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        ErpConfig.model_validate(fields)


def test_error_classes_never_carry_the_message() -> None:
    assert error_class(ModuleNotFoundError("pymssql")) == "driver_missing"
    assert error_class(TimeoutError("host 10.0.0.1")) == "timeout"
    assert error_class(ValueError("secret host name")) == "builtins.ValueError"


def test_an_incomplete_config_is_not_probed() -> None:
    assert probe_connection(ErpConfig(), None).error_class == "incomplete_config"


def test_mssql_without_its_driver_reports_driver_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def no_pymssql(name: str, *args: object, **kwargs: object) -> object:
        if name == "pymssql":
            raise ModuleNotFoundError("no pymssql")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", no_pymssql)
    result = probe_connection(ErpConfig(host="127.0.0.1", database="d", username="u"), "x")
    assert not result.ok and result.error_class == "driver_missing"


# ---- the schedule ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("schedule", "now", "last", "due"),
    [
        (Schedule(enabled=False), ROME_NOON, None, False),
        (Schedule(enabled=True), ROME_NOON, None, True),
        # 12:00 Rome slot passed, a run started at 12:05 Rome: not due again before 13:00
        (Schedule(enabled=True), ROME_NOON, datetime(2026, 11, 27, 11, 5, tzinfo=UTC), False),
        # last run at 11:10 Rome: the 12:00 slot is due
        (Schedule(enabled=True), ROME_NOON, datetime(2026, 11, 27, 10, 10, tzinfo=UTC), True),
        # 01:00 Rome, last hourly run yesterday 19:00, daily at 02:00 not yet: not due
        (
            Schedule(enabled=True),
            datetime(2026, 11, 27, 0, 0, tzinfo=UTC),
            datetime(2026, 11, 26, 18, 1, tzinfo=UTC),
            False,
        ),
        # hourly only, before the window opens: yesterday's 19:00 already ran
        (
            Schedule(enabled=True, daily_at=None),
            datetime(2026, 11, 27, 5, 0, tzinfo=UTC),
            datetime(2026, 11, 26, 18, 30, tzinfo=UTC),
            False,
        ),
    ],
)
def test_the_schedule_slots(
    schedule: Schedule, now: datetime, last: datetime | None, due: bool
) -> None:
    assert is_due(schedule, now, last) is due


def test_daily_only_and_window_checks() -> None:
    daily = Schedule(enabled=True, hourly_from=None, hourly_to=None, daily_at=time(2, 0))
    slot = last_slot(daily, ROME_NOON)
    assert slot is not None and slot.hour == 2
    with pytest.raises(ValueError):
        Schedule(hourly_from=time(19, 0), hourly_to=time(7, 0))
    with pytest.raises(ValueError):
        Schedule(hourly_from=time(7, 0), hourly_to=None)


# ---- the table map ---------------------------------------------------------------------------
def test_the_repo_map_builds_every_erp_table_from_the_confirmed_raw_views() -> None:
    table_map = export_job.load_map()
    assert set(table_map.entries) == set(cs.BY_NAME)
    assert table_map.erp() == {}  # no hand-written contract views: the data machine's build
    assert set(table_map.built()) == set(raw_build.NEEDS)
    assert set(table_map.raw) == set(raw_build.RAW_COLUMNS)
    assert all(e.table and e.table.startswith("innova.") for e in table_map.raw.values())
    assert table_map.unmapped(required=True) == ()
    assert table_map.unmapped(required=False) == ()
    assert "delay_events" in table_map.pipeline()


@pytest.mark.parametrize(
    "content",
    [
        "tables: {po_lines: {view: a.b, todo: x}}",
        "tables: {not_a_table: {view: a.b}}",
        "tables: [1, 2]",
        ": : bad yaml",
        "tables: {delay_events: {build: raw}}",
        "raw: {not_a_raw_table: {table: a.b}}\ntables: {}",
        "raw: {movord: {table: a.b, todo: x}}\ntables: {}",
    ],
)
def test_a_bad_map_is_refused(tmp_path: Path, content: str) -> None:
    path = tmp_path / "map.yaml"
    path.write_text(content)
    with pytest.raises(export_job.MapError):
        export_job.load_map(path)


def test_unmapped_tables_stop_the_job_before_any_connection(tmp_path: Path) -> None:
    table_map = export_job.load_map()
    raw = {**table_map.raw, "movmag": export_job.RawEntry(todo="view not known")}
    outcome = export_job.run_export(
        ErpConfig(host="unreachable.example.test", database="d", username="u"),
        "pw",
        export_job.TableMap(table_map.entries, raw),
        export_root=str(tmp_path),
        now=ROME_NOON,
    )
    assert outcome.status == "unmapped"
    assert "po_lines" in outcome.unmapped and "stock_projection" in outcome.unmapped_optional
    assert "bom_line" not in outcome.unmapped  # does not need the movements
    assert not any(tmp_path.iterdir())


def _full_map() -> export_job.TableMap:
    entries = {
        t.name: export_job.MapEntry(view=f"erp_fixture.{t.name}")
        for t in cs.TABLES
        if not t.optional and t.name != cs.DELAY_EVENTS.name
    }
    entries[cs.DELAY_EVENTS.name] = export_job.MapEntry(pipeline=True)
    entries[cs.RISK_SCORES.name] = export_job.MapEntry(pipeline=True)
    return export_job.TableMap(entries)


@pytest.mark.parametrize(
    ("cfg", "root", "code"),
    [
        ({"output_dir": "/elsewhere"}, "ROOT", "output_outside_root"),
        ({"output_dir": "../escape"}, "ROOT", "output_outside_root"),
        ({"output_dir": ""}, "ROOT", "output_dir_unset"),
        ({"output_dir": "out"}, "", "export_root_unset"),
        ({"output_dir": "out", "engine": "mssql", "readonly_login": False}, "ROOT", None),
    ],
)
def test_the_output_must_stay_inside_the_export_root(
    tmp_path: Path, cfg: dict[str, object], root: str, code: str | None
) -> None:
    base = {"engine": "postgresql", "host": "h", "database": "d", "username": "u"}
    outcome = export_job.run_export(
        ErpConfig.model_validate({**base, **cfg}),
        None,
        _full_map(),
        export_root=str(tmp_path) if root == "ROOT" else root,
        now=ROME_NOON,
    )
    assert outcome.status == "failed"
    assert outcome.error_class == (code or "readonly_login_unconfirmed")


def test_the_machine_lock_guards_the_output(tmp_path: Path) -> None:
    outcome = export_job.run_export(
        ErpConfig(engine="postgresql", host="h", database="d", username="u", output_dir="out"),
        None,
        _full_map(),
        export_root=str(tmp_path),
        now=ROME_NOON,
    )
    assert (outcome.status, outcome.error_class) == ("failed", "machine_lock")  # MACHINE=laptop


# ---- against the test Postgres -------------------------------------------------------------------
def _pg_config(**kw: object) -> tuple[ErpConfig, str]:
    url = make_url(os.environ["TEST_DATABASE_URL"])
    cfg = ErpConfig(
        engine="postgresql",
        host=url.host or "localhost",
        port=url.port,
        database=url.database or "",
        username=url.username or "",
        **kw,  # type: ignore[arg-type]
    )
    return cfg, url.password or ""


PG_TYPES = {
    pa.string(): "TEXT",
    pa.float64(): "DOUBLE PRECISION",
    pa.int64(): "BIGINT",
    pa.int32(): "INTEGER",
    pa.date32(): "DATE",
    pa.bool_(): "BOOLEAN",
}


@pytest.fixture(scope="module")
def erp_fixture(tmp_path_factory: pytest.TempPathFactory, migrated_db: str) -> str:
    """The generated test fixtures as plain tables of an `erp_fixture` schema."""
    package = tmp_path_factory.mktemp("erp-source")
    write_contract(ChainConfig(), package)
    engine = create_engine(migrated_db)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS erp_fixture CASCADE"))
        conn.execute(text("CREATE SCHEMA erp_fixture"))
        for spec in cs.TABLES:
            if spec.optional or spec.name == cs.DELAY_EVENTS.name:
                continue
            table = pq.read_table(package / cs.CONTRACT_DIR / spec.file)
            cols = ", ".join(f'"{n}" {PG_TYPES[t]}' for n, t in spec.columns)
            conn.execute(text(f"CREATE TABLE erp_fixture.{spec.name} ({cols})"))
            names = [n for n, _ in spec.columns]
            rows = table.select(names).to_pylist()
            if rows:
                marks = ", ".join(f":{n}" for n in names)
                quoted = ", ".join(f'"{n}"' for n in names)
                conn.execute(
                    text(f"INSERT INTO erp_fixture.{spec.name} ({quoted}) VALUES ({marks})"), rows
                )
    engine.dispose()
    return str(package)


@pytest.mark.db
def test_probe_connects_read_only_and_reports_a_class_on_failure(migrated_db: str) -> None:
    cfg, password = _pg_config()
    assert probe_connection(cfg, password).ok
    wrong = probe_connection(cfg, "not-the-password")
    assert not wrong.ok and wrong.error_class == "psycopg.OperationalError"
    closed = probe_connection(cfg.model_copy(update={"port": 9}), password, timeout_s=1)
    assert not closed.ok and closed.error_class


@pytest.mark.db
def test_the_export_writes_a_checked_package_and_switches_current(
    erp_fixture: str, tmp_path: Path, silver: None
) -> None:
    cfg, password = _pg_config(output_dir="erp")
    # a previous package with the pipeline's tables: delay_events and risk_scores are carried over
    previous = tmp_path / "erp" / "packages" / "previous"
    write_contract(ChainConfig(), previous)
    (tmp_path / "erp" / "current").symlink_to(Path("packages") / "previous")

    outcome = export_job.run_export(
        cfg, password, _full_map(), export_root=str(tmp_path), now=ROME_NOON
    )
    assert outcome.status == "succeeded", outcome.as_result()
    assert outcome.switched and outcome.carried == ("delay_events", "risk_scores")
    current = (tmp_path / "erp" / "current").resolve()
    assert current.parent.name == "packages" and current.name != "previous"
    package = check_package(current)
    source = check_package(Path(erp_fixture))
    for name in ("po_lines", "bom_line", "mrp_pegging"):
        assert package.row_counts[name] == source.row_counts[name]
    assert package.manifest["source"] == "erp-export" and package.manifest["synthetic"] is False
    assert yaml.safe_dump(outcome.as_result())  # counts and names only


@pytest.mark.db
def test_without_a_current_package_the_export_is_incomplete_and_current_stays(
    erp_fixture: str, tmp_path: Path, silver: None
) -> None:
    cfg, password = _pg_config(output_dir="erp")
    outcome = export_job.run_export(
        cfg, password, _full_map(), export_root=str(tmp_path), now=ROME_NOON
    )
    assert outcome.status == "incomplete" and outcome.missing_pipeline == ("delay_events",)
    assert not (tmp_path / "erp" / "current").exists()
    assert outcome.counts["po_lines"] > 0


@pytest.mark.db
def test_a_query_that_is_not_a_select_never_reaches_the_erp(
    erp_fixture: str, tmp_path: Path, silver: None
) -> None:
    cfg, password = _pg_config(output_dir="erp")
    entries = dict(_full_map().entries)
    entries["po_lines"] = export_job.MapEntry(sql="DELETE FROM erp_fixture.po_lines")
    outcome = export_job.run_export(
        cfg, password, export_job.TableMap(entries), export_root=str(tmp_path), now=ROME_NOON
    )
    assert (outcome.status, outcome.error_class) == ("failed", "unsafe_sql")
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM erp_fixture.po_lines")).scalar()
    engine.dispose()


@pytest.mark.db
def test_a_view_without_the_contract_columns_is_a_mismatch(
    erp_fixture: str, tmp_path: Path, silver: None
) -> None:
    cfg, password = _pg_config(output_dir="erp")
    entries = dict(_full_map().entries)
    entries["bom_header"] = export_job.MapEntry(sql="SELECT 1 AS not_a_contract_column")
    outcome = export_job.run_export(
        cfg, password, export_job.TableMap(entries), export_root=str(tmp_path), now=ROME_NOON
    )
    assert (outcome.status, outcome.error_class) == ("failed", "contract_mismatch")


# ---- the raw build against the test Postgres -----------------------------------------------------
RAW_PG = {str: "TEXT", int: "BIGINT"}


@pytest.fixture(scope="module")
def erp_raw_fixture(migrated_db: str) -> str:
    """The invented raw ERP world of test_raw_build as typed tables of an `erp_raw` schema."""

    def pg_type(values: list[object]) -> str:
        kinds = {type(v) for v in values if v is not None}
        if kinds and kinds <= {datetime, date}:
            return "TIMESTAMP"
        if kinds == {Decimal}:
            return "NUMERIC(18, 9)"
        return RAW_PG.get(next(iter(kinds), str), "TEXT")

    engine = create_engine(migrated_db)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS erp_raw CASCADE"))
        conn.execute(text("CREATE SCHEMA erp_raw"))
        for name, rows in world().items():
            columns = raw_build.RAW_COLUMNS[name]
            types = {c: pg_type([r.get(c) for r in rows]) for c in columns}
            cols = ", ".join(f"{c.lower()} {types[c]}" for c in columns)
            conn.execute(text(f"CREATE TABLE erp_raw.{name} ({cols})"))
            marks = ", ".join(f":{c}" for c in columns)
            names = ", ".join(c.lower() for c in columns)
            conn.execute(
                text(f"INSERT INTO erp_raw.{name} ({names}) VALUES ({marks})"),
                [{c: r.get(c) for c in columns} for r in rows],
            )
    engine.dispose()
    return "erp_raw"


@pytest.mark.db
def test_the_raw_build_export_writes_a_checked_package(
    erp_raw_fixture: str, tmp_path: Path, silver: None
) -> None:
    cfg, password = _pg_config(output_dir="erp")
    previous = tmp_path / "erp" / "packages" / "previous"
    write_contract(ChainConfig(), previous)
    (tmp_path / "erp" / "current").symlink_to(Path("packages") / "previous")
    repo = export_job.load_map()
    raw = {n: export_job.RawEntry(table=f"{erp_raw_fixture}.{n}") for n in raw_build.RAW_COLUMNS}
    raw["giacenze"] = export_job.RawEntry(table=f"{erp_raw_fixture}.giacenze")
    outcome = export_job.run_export(
        cfg,
        password,
        export_job.TableMap(repo.entries, raw),
        export_root=str(tmp_path),
        now=datetime(2025, 6, 30, 10, tzinfo=UTC),
        raw_options=raw_build.RawOptions(stock_anchor=date(2024, 12, 31)),
    )
    assert outcome.status == "succeeded", outcome.as_result()
    assert outcome.switched and outcome.warnings == ()
    package = check_package((tmp_path / "erp" / "current").resolve())
    assert package.row_counts["po_lines"] == 2 and package.row_counts["stock_projection"] > 0
    assert package.manifest["stock"]["anchor"] == "2024-12-31"
    assert package.manifest["notes"]["production_account"] == "derived"
    assert not list((tmp_path / "erp" / "packages").glob(".raw-build-*"))  # scratch removed
