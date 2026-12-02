"""The ERP export job: read the mapped ERP tables (read-only) into a fresh local package.

    <output_dir>/packages/<run_id>/contract/*.parquet + MANIFEST.json
    <output_dir>/current -> packages/<run_id>        (switched only when the contract check passes)

The layout is the nightly's (`nightly/runner.py`), so DATA_DIR (or the nightly's `current`) can
point at `<output_dir>/current` and `make import` / `make contract-check` read it unchanged. The
app never reads the ERP itself: this job is the only code that connects to it.

The table map (`config/erp_export_map.yaml`) says per contract table where it comes from: an ERP
`view` or `sql`, `build: raw` (built from the raw NTS / Cyberplan tables of the map's `raw:` section
by the data machine's own SQL, `steps/s01_email_in/raw_build.py`), the `pipeline` (delay events,
risk scores ...: carried over from the current package), or `todo`. While a required table is
`todo`, or needs a raw table that is `todo`, the job stops before connecting and reports the tables
as unmapped: columns are never invented.

Safety: the output folder must lie inside ERP_EXPORT_ROOT and pass the machine lock (the package
is real data); every query passes the SQL guard; the source session is read-only.
"""

import logging
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from sqlalchemy.exc import SQLAlchemyError

from innova_agent.connections.erp import ErpConfig, build_url, error_class
from innova_agent.machine import MachineLockError, ensure_allowed
from steps.s01_email_in import raw_build
from steps.s01_email_in.export import (
    ExportError,
    data_through,
    export_date_for,
    open_source,
    open_stream,
    query_for,
    to_arrow,
)
from steps.s01_email_in.package import write_package
from steps.s01_email_in.raw_build import RawBuildError, RawOptions
from steps.s01_email_in.sqlguard import UnsafeSqlError
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package
from steps.shared.nightly.config import NightlyConfig, SourceConfig, TableQuery
from steps.shared.stores.current import CurrentError, read_current

log = logging.getLogger(__name__)

DEFAULT_MAP = Path(__file__).resolve().parents[3] / "config" / "erp_export_map.yaml"
KEEP_PACKAGES = 7
FRESH_WITHIN_DAYS = 7
Outcome = Literal["succeeded", "unmapped", "incomplete", "failed"]


class MapError(ValueError):
    """The table map is unreadable or invalid (names the entry, never a value)."""


class MapEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    view: str | None = None
    sql: str | None = None
    build: Literal["raw"] | None = None
    pipeline: bool = False
    todo: str | None = None

    @model_validator(mode="after")
    def _one(self) -> "MapEntry":
        given = [
            self.view is not None,
            self.sql is not None,
            self.build is not None,
            self.pipeline,
            self.todo is not None,
        ]
        if sum(given) != 1:
            raise ValueError("give exactly one of view, sql, build, pipeline or todo")
        return self

    @property
    def from_erp(self) -> bool:
        return self.view is not None or self.sql is not None


class RawEntry(BaseModel):
    """One raw ERP table: a `table` (the build selects only the columns it reads), a hand-written
    `sql` (one SELECT returning at least those columns) or `todo`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    table: str | None = None
    sql: str | None = None
    todo: str | None = None

    @model_validator(mode="after")
    def _one(self) -> "RawEntry":
        if sum(x is not None for x in (self.table, self.sql, self.todo)) != 1:
            raise ValueError("give exactly one of table, sql or todo")
        return self


@dataclass(frozen=True)
class TableMap:
    entries: dict[str, MapEntry]
    raw: dict[str, RawEntry] = field(default_factory=dict)

    def built(self) -> tuple[str, ...]:
        """Contract tables built from the raw tables (`build: raw`), in contract order."""
        return tuple(
            s.name for s in cs.TABLES if s.name in self.entries and self.entries[s.name].build
        )

    def raw_needed(self) -> tuple[str, ...]:
        needed = {r for name in self.built() for r in raw_build.NEEDS[name]}
        return tuple(r for r in raw_build.RAW_COLUMNS if r in needed)

    def _raw_ready(self, name: str) -> bool:
        return all(
            r in self.raw and self.raw[r].todo is None for r in raw_build.NEEDS.get(name, ())
        )

    def erp(self) -> dict[str, TableQuery]:
        return {
            n: TableQuery(view=e.view, sql=e.sql) for n, e in self.entries.items() if e.from_erp
        }

    def pipeline(self) -> tuple[str, ...]:
        return tuple(n for n, e in self.entries.items() if e.pipeline)

    def unmapped(self, *, required: bool) -> tuple[str, ...]:
        """Contract tables with a `todo` (or no entry at all), required or optional ones."""
        return tuple(
            spec.name
            for spec in cs.TABLES
            if spec.optional != required
            and (
                spec.name not in self.entries
                or self.entries[spec.name].todo is not None
                or (self.entries[spec.name].build is not None and not self._raw_ready(spec.name))
            )
        )


def load_map(path: Path | None = None) -> TableMap:
    target = path or DEFAULT_MAP
    try:
        raw = yaml.safe_load(target.read_text("utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise MapError(f"cannot read the table map: {type(exc).__name__}") from None
    tables = raw.get("tables") if isinstance(raw, dict) else None
    if not isinstance(tables, dict):
        raise MapError("the table map needs a `tables:` mapping")
    unknown = sorted(set(tables) - set(cs.BY_NAME))
    if unknown:
        raise MapError(f"unknown contract tables in the map: {unknown}")
    entries: dict[str, MapEntry] = {}
    for name, value in tables.items():
        try:
            entries[name] = MapEntry.model_validate(value)
        except ValidationError:
            raise MapError(
                f"map entry {name}: give exactly one of view, sql, build, pipeline, todo"
            ) from None
        if entries[name].build is not None and name not in raw_build.NEEDS:
            raise MapError(f"map entry {name}: not a table the raw build makes")
    raw_section = raw.get("raw") or {}
    if not isinstance(raw_section, dict):
        raise MapError("the map's `raw:` section must be a mapping")
    unknown_raw = sorted(set(raw_section) - set(raw_build.RAW_COLUMNS))
    if unknown_raw:
        raise MapError(f"unknown raw tables in the map: {unknown_raw}")
    raw_entries: dict[str, RawEntry] = {}
    for name, value in raw_section.items():
        try:
            raw_entries[name] = RawEntry.model_validate(value)
        except ValidationError:
            raise MapError(f"raw entry {name}: give exactly one of table, sql, todo") from None
    return TableMap(entries, raw_entries)


@dataclass
class ExportOutcome:
    status: Outcome
    counts: dict[str, int] = field(default_factory=dict)
    unmapped: tuple[str, ...] = ()
    unmapped_optional: tuple[str, ...] = ()
    carried: tuple[str, ...] = ()
    missing_pipeline: tuple[str, ...] = ()
    error_class: str | None = None
    switched: bool = False
    warnings: tuple[str, ...] = ()

    def as_result(self) -> dict[str, Any]:
        """What the jobs table keeps: counts and table names only."""
        return {
            "status": self.status,
            "counts": dict(sorted(self.counts.items())),
            "unmapped": list(self.unmapped),
            "unmapped_optional": list(self.unmapped_optional),
            "carried": list(self.carried),
            "missing_pipeline": list(self.missing_pipeline),
            "error_class": self.error_class,
            "switched": self.switched,
            "warnings": list(self.warnings),
        }


def resolve_output(cfg: ErpConfig, export_root: str) -> Path:
    """The output folder, refused unless it lies inside ERP_EXPORT_ROOT (an admin may not make
    the API write anywhere else)."""
    if not export_root.strip():
        raise PermissionError("export_root_unset")
    if not cfg.output_dir.strip():
        raise PermissionError("output_dir_unset")
    root = Path(export_root).expanduser().resolve()
    out = Path(cfg.output_dir).expanduser()
    out = (out if out.is_absolute() else root / out).resolve()
    if not out.is_relative_to(root):
        raise PermissionError("output_outside_root")
    return out


def _carry(previous: Path | None, names: tuple[str, ...]) -> dict[str, pa.Table]:
    """The pipeline tables of the current package (contract schema), when it has them."""
    if previous is None:
        return {}
    carried: dict[str, pa.Table] = {}
    for name in names:
        path = previous / cs.CONTRACT_DIR / cs.BY_NAME[name].file
        if path.is_file():
            carried[name] = pq.read_table(path)
    return carried


def run_export(
    cfg: ErpConfig,
    password: str | None,
    table_map: TableMap,
    *,
    export_root: str,
    now: datetime,
    raw_options: RawOptions | None = None,
) -> ExportOutcome:
    """One export run. Never raises for an expected failure: the outcome names the error class."""
    unmapped = table_map.unmapped(required=True)
    optional = table_map.unmapped(required=False)
    if unmapped:
        return ExportOutcome("unmapped", unmapped=unmapped, unmapped_optional=optional)
    if not cfg.complete:
        return ExportOutcome("failed", error_class="incomplete_config")
    if cfg.engine == "mssql" and not cfg.readonly_login:
        return ExportOutcome("failed", error_class="readonly_login_unconfirmed")
    try:
        output = resolve_output(cfg, export_root)
        ensure_allowed(False, output, "ERP export output")
    except PermissionError as exc:
        return ExportOutcome("failed", error_class=str(exc))
    except MachineLockError:
        return ExportOutcome("failed", error_class="machine_lock")

    nightly = NightlyConfig(output_root=output, keep_packages=KEEP_PACKAGES)
    as_of = now.date()
    package = nightly.packages_dir / f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    source = SourceConfig(
        url=build_url(cfg, None).render_as_string(hide_password=False),
        trust_readonly_login=cfg.readonly_login,
    )
    tables: dict[str, pa.Table] = {}
    built = raw_build.RawResult(tables={})
    try:
        queries = {name: query_for(name, q) for name, q in table_map.erp().items()}
        if queries:
            with open_source(source, password=password) as fetch:
                for spec in cs.TABLES:
                    if spec.name in queries:
                        columns, rows = fetch(queries[spec.name])
                        tables[spec.name] = to_arrow(spec, columns, rows)
        if table_map.built():
            nightly.packages_dir.mkdir(parents=True, exist_ok=True)
            built = build_raw(
                source,
                password,
                table_map,
                as_of,
                raw_options or RawOptions(),
                nightly.packages_dir,
            )
            tables.update(built.tables)
    except ExportError as exc:
        log.warning("erp export: table does not fit the contract (%s)", type(exc).__name__)
        return ExportOutcome("failed", error_class="contract_mismatch", unmapped_optional=optional)
    except RawBuildError as exc:
        log.warning("erp export: raw build stopped: %s", exc)  # names only, never a value
        return ExportOutcome("failed", error_class="raw_build_check", unmapped_optional=optional)
    except (SQLAlchemyError, OSError, ImportError, UnsafeSqlError, duckdb.Error) as exc:
        return ExportOutcome("failed", error_class=error_class(exc), unmapped_optional=optional)

    try:
        previous = read_current(nightly.current)
    except CurrentError:  # a real folder named `current`, or a pointer leaving the folder
        return ExportOutcome("failed", error_class="current_invalid", unmapped_optional=optional)
    carried = _carry(previous, table_map.pipeline())
    missing = tuple(
        n for n in table_map.pipeline() if n not in carried and not cs.BY_NAME[n].optional
    )
    through = data_through(tables, as_of)
    all_tables = {**carried, **tables}
    counts = write_package(
        package,
        all_tables,
        synthetic=False,
        export_date=export_date_for(as_of, through, FRESH_WITHIN_DAYS),
        source="erp-export",
        run_date=as_of,
        data_through=through,
        extra=_manifest_blocks(built),
    )
    outcome = ExportOutcome(
        "incomplete" if missing else "succeeded",
        counts=counts,
        unmapped_optional=tuple(n for n in optional if n not in tables),
        carried=tuple(sorted(carried)),
        missing_pipeline=missing,
        warnings=tuple(built.warnings),
    )
    if missing:
        return outcome  # an ERP-only package: kept for a look, `current` not switched
    try:
        check_package(package)
    except ContractError:
        outcome.status, outcome.error_class = "failed", "contract_check"
        return outcome
    # imported here: the runner pulls in the scoring step (numpy), which the API image does not
    # install, and the API imports this module for "Run export now"
    from innova_agent.nightly.runner import prune_packages, swap_current

    swap_current(nightly, package)
    prune_packages(nightly)
    outcome.switched = True
    return outcome


def build_raw(
    source: SourceConfig,
    password: str | None,
    table_map: TableMap,
    as_of: date,
    options: RawOptions,
    work_dir: Path,
) -> raw_build.RawResult:
    """Stream the raw tables into a scratch DuckDB file under `work_dir` (the export folder: real
    data stays where the package goes) and build the `build: raw` contract tables from them."""
    stock = table_map.raw.get("giacenze")
    if stock is not None and stock.table and options.stock_source_date is None:
        options = replace(options, stock_source_date=raw_build.source_date(stock.table))
    with tempfile.TemporaryDirectory(prefix=".raw-build-", dir=work_dir) as scratch:
        con = duckdb.connect(str(Path(scratch) / "raw.duckdb"))
        try:
            con.execute(f"SET temp_directory = '{Path(scratch) / 'spill'}'")
            con.execute("SET preserve_insertion_order = false")
            loaded: set[str] = set()
            with open_stream(source, password=password) as stream:
                for name in table_map.raw_needed():
                    entry = table_map.raw[name]
                    sql = raw_build.raw_query(entry.table, name) if entry.table else entry.sql
                    raw_build.load_raw(con, name, stream(sql or ""))
                    loaded.add(name)
            return raw_build.build(con, table_map.built(), as_of, options, loaded)
        finally:
            con.close()


def _manifest_blocks(built: raw_build.RawResult) -> dict[str, Any]:
    """The raw build's manifest blocks: dates, labels and counts only."""
    if not built.tables:
        return {}
    notes: dict[str, Any] = {
        "raw_build": "steps/s01_email_in/raw_build.py (the data machine's SQL)"
    }
    if "production_account" in built.notes:
        notes["production_account"] = built.notes["production_account"]
    blocks: dict[str, Any] = {"notes": notes}
    if "stock" in built.notes:
        blocks["stock"] = built.notes["stock"]
        notes["stock_projection"] = built.notes["stock"]["label"]
    if built.warnings:
        notes["raw_build_warnings"] = list(built.warnings)
    return blocks
