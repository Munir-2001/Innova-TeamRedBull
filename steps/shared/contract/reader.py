# Shared (all steps): checks a package against the schema and opens it read-only.
# Input -> output: package folder -> checked DuckDB connection.
# Called by: shared/data/contract_data.py, shared/engine/run.py (make contract-check).
"""Checks a contract package in `$DATA_DIR/contract/` and opens it read-only.

The whole package is checked before anything reads it (`docs/reference/data-contract.md` B1):
manifest and version, every required table and column with its type, keys unique and not
null, required columns not null, enum values known, row counts equal to the manifest. Every
problem is collected and reported together; no values are printed, only names and counts.
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.machine import allows, current_machine, ensure_allowed
from steps.shared.contract import schema as cs


class ContractError(ValueError):
    """The package does not follow the contract; `problems` lists every finding."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("data contract check failed:\n- " + "\n- ".join(problems))


@dataclass(frozen=True)
class ContractPackage:
    root: Path
    manifest: dict[str, Any]
    tables: tuple[str, ...]  # tables present (optional ones may be missing)
    row_counts: dict[str, int]
    warnings: tuple[str, ...] = ()  # orphan links: reported, not fatal (real data may have some)
    stale: tuple[str, ...] = ()  # feeds that end too long before export_date (`cs.FRESHNESS`)

    @property
    def synthetic(self) -> bool:
        return bool(self.manifest.get("synthetic"))

    def path(self, table: str) -> Path:
        return self.root / cs.BY_NAME[table].file


def _manifest(root: Path, problems: list[str]) -> dict[str, Any]:
    path = root / cs.MANIFEST
    if not path.is_file():
        problems.append(f"{cs.MANIFEST} missing in {root}")
        return {}
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        problems.append(f"{cs.MANIFEST} is not valid JSON")
        return {}
    if not isinstance(loaded, dict):
        problems.append(f"{cs.MANIFEST} must be a JSON object")
        return {}
    manifest: dict[str, Any] = loaded
    if str(manifest.get("contract_version")) != cs.CONTRACT_VERSION:
        problems.append(
            f"contract_version {manifest.get('contract_version')!r} != {cs.CONTRACT_VERSION!r}"
        )
    if not isinstance(manifest.get("synthetic"), bool):
        problems.append("manifest: synthetic must be true or false")
    try:
        export_date = date.fromisoformat(str(manifest.get("export_date")))
    except ValueError:
        problems.append("manifest: export_date must be an ISO date")
        export_date = None
    # optional since 17 Nov 2026 (the nightly writes them; older manifests have neither)
    for field in ("run_date", "data_through"):
        value = manifest.get(field)
        if value is None:
            continue
        try:
            day = date.fromisoformat(str(value))
        except ValueError:
            problems.append(f"manifest: {field} must be an ISO date or null")
            continue
        if field == "data_through" and export_date is not None and day > export_date:
            problems.append("manifest: data_through is after export_date")
    if not isinstance(manifest.get("row_counts"), dict):
        problems.append("manifest: row_counts missing")
    return manifest


_DUCKDB_NAME = {kind: min(names) for kind, names in cs.DUCKDB_TYPES.items()}


def _q(column: str) -> str:
    return '"' + column.replace('"', '""') + '"'


def _scalar(rel: duckdb.DuckDBPyRelation) -> int:
    rows = rel.fetchall()
    return int(rows[0][0]) if rows else 0


def _check_table(
    con: duckdb.DuckDBPyConnection, spec: cs.TableSpec, path: Path, problems: list[str]
) -> int:
    rel = con.read_parquet(str(path))
    types = dict(zip(rel.columns, (str(t) for t in rel.types), strict=True))
    for column, kind in spec.columns:
        if column not in types:
            if column not in spec.optional_columns:
                problems.append(f"{spec.name}: column {column} missing")
        elif types[column] not in cs.DUCKDB_TYPES[kind]:
            problems.append(f"{spec.name}.{column}: type {types[column]}, expected {kind}")
    present = [c for c in (*spec.key, *spec.required) if c in types]
    for column in dict.fromkeys(present):
        q = _q(column)
        bad = f"{q} IS NULL"
        if types[column] == "DOUBLE":
            bad += f" OR isnan({q})"
        elif types[column] == "VARCHAR" and column != "s":  # the series is often ''
            bad += f" OR trim({q}) = ''"
        nulls = _scalar(rel.filter(bad).aggregate("count(*)"))
        if nulls:
            problems.append(f"{spec.name}.{column}: {nulls} null or empty values")
    if all(c in types for c in spec.key):
        keys = ", ".join(_q(c) for c in spec.key)
        dupes = _scalar(
            rel.aggregate(f"{keys}, count(*) AS c").filter("c > 1").aggregate("count(*)")
        )
        if dupes:
            problems.append(f"{spec.name}: {dupes} duplicated keys ({', '.join(spec.key)})")
    kinds = dict(spec.columns)
    for column, kind in spec.columns:
        if kind == cs.DATE and types.get(column) in cs.DUCKDB_TYPES[cs.DATE]:
            q = _q(column)
            outside = _scalar(
                rel.filter(f"{q} < DATE '{cs.DATE_MIN}' OR {q} > DATE '{cs.DATE_MAX}'").aggregate(
                    "count(*)"
                )
            )
            if outside:
                problems.append(
                    f"{spec.name}.{column}: {outside} dates outside {cs.DATE_MIN} .. {cs.DATE_MAX}"
                    " (a placeholder for no date? send null)"
                )
    for group in spec.required_any:
        if all(c in types for c in group):
            none = _scalar(
                rel.filter(" AND ".join(f"{_q(c)} IS NULL" for c in group)).aggregate("count(*)")
            )
            if none:
                problems.append(f"{spec.name}: {none} rows with none of ({', '.join(group)})")
    parsers = [(c, f"TRY_CAST(left({_q(c)}, 10) AS DATE)", "a date") for c in spec.text_dates]
    parsers += [(c, f"TRY_CAST({_q(c)} AS DOUBLE)", "a number") for c in spec.text_numbers]
    for column, parsed, what in parsers:
        if types.get(column) == "VARCHAR":
            unparsed = _scalar(
                rel.filter(f"{_q(column)} IS NOT NULL AND {parsed} IS NULL").aggregate("count(*)")
            )
            if unparsed:
                problems.append(f"{spec.name}.{column}: {unparsed} values do not parse as {what}")
    for column in spec.nonnegative:
        # a wrong type is reported above; comparing it with 0 would fail on the cast
        if column in types and types[column] in cs.DUCKDB_TYPES[kinds[column]]:
            negative = _scalar(rel.filter(f"{_q(column)} < 0").aggregate("count(*)"))
            if negative:
                problems.append(f"{spec.name}.{column}: {negative} negative values")
    for column, allowed in spec.enums.items():
        if column not in types:
            continue
        values = {v for (v,) in rel.project(_q(column)).distinct().fetchall() if v is not None}
        unknown = sorted(str(v) for v in values - allowed)
        if unknown:
            problems.append(f"{spec.name}.{column}: unknown values {unknown[:5]}")
    rows = _scalar(rel.aggregate("count(*)"))
    if spec.nonempty and rows == 0:
        problems.append(f"{spec.name}: no rows (a broken view or filter?)")
    return rows


def check_package(data_dir: Path) -> ContractPackage:
    """Validate `data_dir/contract`; raises ContractError listing every problem."""
    root = Path(data_dir) / cs.CONTRACT_DIR
    problems: list[str] = []
    manifest = _manifest(root, problems)
    _machine_lock(root, manifest, problems)
    expected = manifest.get("row_counts")
    expected = expected if isinstance(expected, dict) else {}
    counts: dict[str, int] = {}
    with duckdb.connect() as con:
        for spec in cs.TABLES:
            path = root / spec.file
            if not path.is_file():
                if not spec.optional:
                    problems.append(f"{spec.file} missing")
                continue
            counts[spec.name] = _check_table(con, spec, path, problems)
            _check_count(spec.name, counts[spec.name], expected, problems)
        warnings = _orphans(con, root, counts) if not problems else []
        stale = _stale(con, counts, manifest) if not problems else []
    if problems:
        raise ContractError(problems)
    return ContractPackage(
        root=root, manifest=manifest, tables=tuple(counts), row_counts=counts,
        warnings=tuple(warnings), stale=tuple(stale),
    )  # fmt: skip


def _machine_lock(root: Path, manifest: dict[str, Any], problems: list[str]) -> None:
    """On MACHINE=laptop, refuse a package not marked synthetic before any table is read
    (`innova_agent.machine`). A missing or broken manifest is reported as such, also unread."""
    flag = manifest.get("synthetic")
    synthetic = flag if isinstance(flag, bool) else None
    if allows(current_machine(), synthetic, root):
        return
    if problems:
        raise ContractError(problems)
    ensure_allowed(synthetic, root, "contract package")


def _check_count(name: str, count: int, expected: dict[str, Any], problems: list[str]) -> None:
    want = expected.get(name)
    if not isinstance(want, int) or isinstance(want, bool):
        problems.append(f"{name}: manifest row count missing")
    elif want != count:
        problems.append(f"{name}: {count} rows, manifest says {want}")


def _orphans(con: duckdb.DuckDBPyConnection, root: Path, counts: dict[str, int]) -> list[str]:
    """Rows whose link points at nothing (`docs/reference/data-contract.md` Part A, keys and
    links)."""
    for name in counts:
        con.register(name, con.read_parquet(str(root / cs.BY_NAME[name].file)))
    out = []
    for child, child_cols, parent, parent_cols in cs.LINKS:
        if child not in counts or parent not in counts:
            continue
        on = " AND ".join(
            f"c.{_q(a)} = p.{_q(b)}" for a, b in zip(child_cols, parent_cols, strict=True)
        )
        sql = f"SELECT count(*) FROM {child} c ANTI JOIN {parent} p ON {on}"  # noqa: S608
        orphans = con.sql(sql).fetchall()[0][0]
        if orphans:
            out.append(f"{child} -> {parent}: {orphans} rows link to nothing")
    return out


def _stale(
    con: duckdb.DuckDBPyConnection, counts: dict[str, int], manifest: dict[str, Any]
) -> list[str]:
    """Feeds present in the package whose latest day is more than their limit before
    `export_date` (`cs.FRESHNESS`), or that are empty. Day counts only, never a date. The tables
    were registered by `_orphans`."""
    export_date = date.fromisoformat(str(manifest["export_date"]))
    out = []
    for name, latest_sql, max_days in cs.FRESHNESS:
        if name not in counts:
            continue
        latest = con.sql(f"SELECT {latest_sql} FROM {name}").fetchall()[0][0]  # noqa: S608
        if latest is None:
            out.append(f"{name}: no rows (no {name} for the engine on any day)")
            continue
        behind = (export_date - latest).days
        if behind > max_days:
            out.append(f"{name}: ends {behind} days before export_date (limit {max_days})")
    return out


def _with_optional_columns(
    rel: duckdb.DuckDBPyRelation, spec: cs.TableSpec
) -> duckdb.DuckDBPyRelation:
    """An optional column the file lacks is added as all null, so every query can name it."""
    missing = [c for c in spec.optional_columns if c not in rel.columns]
    if not missing:
        return rel
    kinds = dict(spec.columns)
    extra = ", ".join(f"NULL::{_DUCKDB_NAME[kinds[c]]} AS {_q(c)}" for c in missing)
    return rel.project(f"*, {extra}")


def load_table(
    con: duckdb.DuckDBPyConnection, package: ContractPackage, name: str, *, materialize: bool
) -> None:
    """One table of `package` on `con`: loaded into memory (`materialize`) or a parquet view."""
    rel = _with_optional_columns(con.read_parquet(str(package.path(name))), cs.BY_NAME[name])
    if materialize:
        rel.create(name)
    else:
        con.register(name, rel)


def open_contract(
    data_dir: Path, *, materialize: bool = True
) -> tuple[ContractPackage, duckdb.DuckDBPyConnection]:
    """Check the package, then return an in-memory DuckDB with one relation per table.

    `materialize` (default) loads each table into DuckDB memory once, in file order: the same
    rows as the parquet files, but the engine's joins no longer re-read and decompress the
    files (on the real-scale package the sub-assembly climb drops from ~10 s to ~0.1 s and the
    peak memory from ~4.3 GB to ~1 GB; docs/reference/perf.md). `materialize=False` keeps the former
    parquet views (the baseline the output-equality tests compare against)."""
    package = check_package(data_dir)
    con = duckdb.connect()
    try:
        for name in package.tables:
            load_table(con, package, name, materialize=materialize)
    except Exception:
        con.close()
        raise
    return package, con
