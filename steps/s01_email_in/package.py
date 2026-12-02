# Step 1 · Email in: writes, copies and updates a contract package.
# Input -> output: tables -> package folder + manifest.
# Called by: s01_email_in/export.py, s08_supplier_score/score.py.
"""Write, copy and update a contract package (`<data_dir>/contract/*.parquet` + MANIFEST.json).

The same layout as `fixtures.chain_writer`: every table is written to a staging folder that is
renamed into place, so a reader never sees a half-written package. `replace_table` rewrites one
table and the manifest's row count through temporary files and `os.replace`.
"""

import json
import os
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from steps.shared.contract import schema as cs


def write_package(
    data_dir: Path,
    tables: dict[str, pa.Table],
    *,
    synthetic: bool,
    export_date: date,
    source: str,
    run_date: date | None = None,
    data_through: date | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Write `tables` (contract names → Arrow tables in the contract schema) under `data_dir`.

    With `run_date` (the nightly) the manifest also says when the export ran and how far its data
    reaches (`data_through`, null when no business date was found). `extra` adds manifest blocks
    (e.g. the raw build's `stock` and `notes`: names, dates and counts only)."""
    root = data_dir / cs.CONTRACT_DIR
    staging = data_dir / f".{cs.CONTRACT_DIR}.tmp"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name, table in tables.items():
        pq.write_table(table, staging / cs.BY_NAME[name].file)
    counts = {name: table.num_rows for name, table in tables.items()}
    manifest = {
        "contract_version": cs.CONTRACT_VERSION,
        "synthetic": synthetic,
        "export_date": export_date.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": source,
        "row_counts": counts,
    }
    if run_date is not None:
        manifest["run_date"] = run_date.isoformat()
        manifest["data_through"] = data_through.isoformat() if data_through else None
    manifest.update(extra or {})
    _write_json(staging / cs.MANIFEST, manifest)
    shutil.rmtree(root, ignore_errors=True)
    staging.rename(root)
    return counts


def read_manifest(data_dir: Path) -> dict[str, Any]:
    loaded = json.loads((data_dir / cs.CONTRACT_DIR / cs.MANIFEST).read_text("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("manifest is not a JSON object")
    return loaded


def copy_package(src_data_dir: Path, dst_data_dir: Path) -> None:
    """Copy the contract folder of one data dir into another (the new package of the night)."""
    dst = dst_data_dir / cs.CONTRACT_DIR
    if dst.exists():
        raise FileExistsError(f"{dst} already exists")
    shutil.copytree(src_data_dir / cs.CONTRACT_DIR, dst)


def replace_table(data_dir: Path, name: str, table: pa.Table) -> None:
    """Rewrite one table of the package and its manifest row count."""
    root = data_dir / cs.CONTRACT_DIR
    target = root / cs.BY_NAME[name].file
    tmp = target.with_name(f".{target.name}.tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, target)
    manifest = read_manifest(data_dir)
    manifest["row_counts"] = {**manifest.get("row_counts", {}), name: table.num_rows}
    tmp_manifest = root / f".{cs.MANIFEST}.tmp"
    _write_json(tmp_manifest, manifest)
    os.replace(tmp_manifest, root / cs.MANIFEST)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
