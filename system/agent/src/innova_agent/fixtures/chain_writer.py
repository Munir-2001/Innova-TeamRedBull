"""Writes the synthetic contract package (`$DATA_DIR/contract/`) and its named cases (truth)."""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from innova_agent.fixtures.chain_tables import build_contract_tables
from innova_agent.fixtures.chain_world import ChainConfig, World, build_world
from innova_agent.fixtures.writer import RealDataGuardError, ensure_synthetic_target
from steps.shared.contract import schema as cs

CASES_FILE = "truth/chain_cases.json"


def _guard(out_dir: Path) -> None:
    ensure_synthetic_target(out_dir)
    manifest = out_dir / cs.CONTRACT_DIR / cs.MANIFEST
    if not manifest.exists():
        return
    try:
        loaded = json.loads(manifest.read_text("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        loaded = None
    if not (isinstance(loaded, dict) and loaded.get("synthetic") is True):
        raise RealDataGuardError(f"{manifest.parent} is not a synthetic contract package; refusing")


def write_contract(cfg: ChainConfig, out_dir: Path) -> tuple[World, dict[str, int]]:
    """Build the synthetic chain and write every contract table, the manifest and the cases."""
    _guard(out_dir)
    world = build_world(cfg)
    tables = build_contract_tables(world)
    root = out_dir / cs.CONTRACT_DIR
    staging = out_dir / f".{cs.CONTRACT_DIR}.tmp"  # written fully, then swapped in
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name, rows in tables.items():
        spec = cs.BY_NAME[name]
        pq.write_table(pa.Table.from_pylist(rows, schema=spec.schema), staging / spec.file)
    counts = {name: len(rows) for name, rows in tables.items()}
    manifest = {
        "contract_version": cs.CONTRACT_VERSION,
        "synthetic": True,
        "seed": cfg.seed,
        "export_date": cfg.export_date.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "row_counts": counts,
    }
    (staging / cs.MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(root, ignore_errors=True)
    staging.rename(root)
    cases = out_dir / CASES_FILE
    cases.parent.mkdir(parents=True, exist_ok=True)
    cases.write_text(json.dumps(world.cases, indent=2, default=str) + "\n", encoding="utf-8")
    return world, counts
