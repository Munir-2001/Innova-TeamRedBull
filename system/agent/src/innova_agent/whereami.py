"""`innova-agent whereami`: which machine profile and which data this checkout would use.

Reads only the settings and the two manifests (`DATA_DIR/contract/MANIFEST.json` and the
analytics store's `DATA_DIR/MANIFEST.json`): the synthetic flag, the export date and the number
of tables. It never opens a table and never prints a value from the data.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from innova_agent.config import Settings
from innova_agent.machine import CONTRACT_MANIFEST, MANIFEST, allows, read_synthetic_flag

ANALYTICS_DB = "innova_analytics.duckdb"
OK, NO = "✓", "✗"


@dataclass(frozen=True)
class Marker:
    """What one manifest says: present or not, and its synthetic flag (None = no marker)."""

    present: bool
    synthetic: bool | None
    export_date: str | None = None
    tables: int | None = None

    @property
    def kind(self) -> str:
        if not self.present:
            return "absent"
        if self.synthetic is None:
            return "real (no synthetic marker)"
        return "synthetic" if self.synthetic else "real"


def _manifest_facts(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def package_marker(data_dir: Path) -> Marker:
    root = data_dir / CONTRACT_MANIFEST.parent
    if not root.is_dir():
        return Marker(present=False, synthetic=None)
    manifest = root / MANIFEST
    facts = _manifest_facts(manifest)
    counts = facts.get("row_counts")
    export_date = facts.get("export_date")
    return Marker(
        present=True,
        synthetic=read_synthetic_flag(manifest),
        export_date=str(export_date) if export_date else None,
        tables=len(counts) if isinstance(counts, dict) else None,
    )


def store_marker(data_dir: Path) -> Marker:
    if not (data_dir / ANALYTICS_DB).is_file():
        return Marker(present=False, synthetic=None)
    facts = _manifest_facts(data_dir / MANIFEST)
    export_date = facts.get("export_date")
    return Marker(
        present=True,
        synthetic=read_synthetic_flag(data_dir / MANIFEST),
        export_date=str(export_date) if export_date else None,
    )


@dataclass(frozen=True)
class Report:
    lines: tuple[str, ...]
    allowed: bool


def _verdict(
    settings: Settings, data_dir: Path, exists: bool, markers: tuple[Marker, ...]
) -> tuple[bool, str]:
    machine = settings.machine
    if not exists:
        return False, f"{NO} DATA_DIR does not exist: nothing to open"
    present = [m for m in markers if m.present]
    if not present:
        return False, f"{NO} DATA_DIR holds no contract package and no analytics store"
    if all(allows(machine, m.synthetic, data_dir) for m in present):
        kinds = sorted({m.kind for m in present})
        return True, f"{OK} allowed: MACHINE={machine} may open {' + '.join(kinds)} data"
    if machine == "local":
        return False, (
            f"{NO} refused: MACHINE=local opens real data only under REAL_DATA_ROOT "
            f"({Path(settings.real_data_root).expanduser()}) and outside the repo; DATA_DIR "
            "resolves elsewhere."
        )
    return False, (
        f"{NO} refused: MACHINE={machine} may only open synthetic data and DATA_DIR holds real "
        "data. Point DATA_DIR at the synthetic folder, or set MACHINE=silver on the silver Mac."
    )


def describe(settings: Settings) -> Report:
    data_dir = Path(settings.data_dir).expanduser().resolve()
    exists = data_dir.is_dir()
    package = package_marker(data_dir) if exists else Marker(False, None)
    store = store_marker(data_dir) if exists else Marker(False, None)
    lines = [
        f"MACHINE          {settings.machine}",
        f"DATA_DIR         {data_dir} ({'exists' if exists else 'missing'})",
        f"contract package {package.kind}"
        + (
            f", export_date {package.export_date or '?'}, "
            f"{package.tables if package.tables is not None else '?'} tables"
            if package.present
            else ""
        ),
        f"analytics store  {store.kind}"
        + (f", export_date {store.export_date}" if store.present and store.export_date else ""),
        f"LLM_PROVIDER     {settings.llm_provider} (model {settings.llm_model})",
        f"DEMO_REAL_DATA   {str(settings.demo_real_data).lower()}",
        f"ROLE_MODEL       {settings.role_model}",
        f"PLANNER_SCOPING  {settings.planner_scoping}",
        f"MARGIN_T2        {settings.margin_t2}",
        f"WORKDAYS         {settings.workdays}",
        f"STOCK_MODE       {settings.stock_mode}"
        + (
            f" (max age {settings.stock_max_age_days} days; overlap {settings.stock_overlap}, "
            f"item {settings.stock_item}, backfill {settings.stock_backfill})"
            if settings.stock_mode == "on"
            else ""
        ),
        f"SHOW_EMAIL_TEXT  {str(settings.show_email_text).lower()}",
    ]
    if settings.machine == "local":
        lines.append(f"REAL_DATA_ROOT   {Path(settings.real_data_root).expanduser()}")
    allowed, verdict = _verdict(settings, data_dir, exists, (package, store))
    return Report(lines=(*lines, verdict), allowed=allowed)
