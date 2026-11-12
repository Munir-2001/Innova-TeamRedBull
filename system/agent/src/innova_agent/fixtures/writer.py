"""Writes a synthetic dataset with the same file layout as the real DATA_DIR."""

import json
from collections import defaultdict
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from innova_agent.fixtures.export import ANALYTICS_DB, Table, build_tables
from innova_agent.fixtures.scenario import GeneratorConfig, simulate

MANIFEST = "MANIFEST.json"
CONTRACT_DIR = "contract"  # steps.shared.contract.schema.CONTRACT_DIR


class RealDataGuardError(RuntimeError):
    """Raised when the target folder holds data that is not marked synthetic."""


def _is_synthetic(manifest: Path) -> bool:
    try:
        loaded = json.loads(manifest.read_text("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    return isinstance(loaded, dict) and loaded.get("synthetic") is True


def ensure_synthetic_target(out_dir: Path) -> None:
    """Refuse to write into a folder holding real data (no synthetic MANIFEST).

    A contract package alone (the nightly's `current`, no analytics store) counts too: its
    manifest must say synthetic, else nothing is written next to it.
    """
    package = out_dir / CONTRACT_DIR / MANIFEST
    if package.exists() and not _is_synthetic(package):
        raise RealDataGuardError(
            f"{package.parent} is not a synthetic contract package; refusing to write next to it"
        )
    if not (out_dir / ANALYTICS_DB).exists():
        return
    manifest = out_dir / MANIFEST
    is_synthetic = manifest.exists() and json.loads(manifest.read_text("utf-8")).get("synthetic")
    if not is_synthetic:
        raise RealDataGuardError(
            f"{out_dir} contains {ANALYTICS_DB} without a synthetic manifest; refusing to overwrite"
        )


def _write_duckdb(path: Path, tables: list[Table]) -> None:
    path.unlink(missing_ok=True)
    with duckdb.connect(str(path)) as con:
        for table in tables:
            arrow = table.to_arrow()  # noqa: F841 - referenced by name in SQL
            con.execute(f'CREATE TABLE "{table.name}" AS SELECT * FROM arrow')  # noqa: S608


def write_tables(tables: list[Table], cfg: GeneratorConfig, out_dir: Path) -> dict[str, int]:
    ensure_synthetic_target(out_dir)
    databases: dict[str, list[Table]] = defaultdict(list)
    for table in tables:
        target = out_dir / table.dest
        target.parent.mkdir(parents=True, exist_ok=True)
        if table.dest.endswith(".duckdb"):
            databases[table.dest].append(table)
        else:
            pq.write_table(table.to_arrow(), target)
    for dest, group in databases.items():
        _write_duckdb(out_dir / dest, group)
    counts = {t.name: len(t.rows) for t in tables}
    manifest = {
        "synthetic": True,
        "seed": cfg.seed,
        "start": cfg.start.isoformat(),
        "export_date": cfg.export_date.isoformat(),
        "counts": counts,
    }
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return counts


def write_dataset(cfg: GeneratorConfig, out_dir: Path) -> dict[str, int]:
    """Simulate, export to dictionary tables and write them under `out_dir`."""
    ensure_synthetic_target(out_dir)
    return write_tables(build_tables(simulate(cfg)), cfg, out_dir)
