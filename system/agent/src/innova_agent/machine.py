"""The machine profile (`MACHINE=laptop|silver`) and the real-data lock.

The app runs on Innova's live data under `DATA_DIR` (`MACHINE=silver`); the tests run on the
generated test fixtures (`MACHINE=laptop`). Only the git-ignored `.env` chooses. On
`MACHINE=laptop` (the default when unset, the safe side) every opening point refuses a data
package or analytics store that is not marked synthetic:

- the contract package: `contract/MANIFEST.json` must say `"synthetic": true`
  (`contract.reader.check_package`, hence `open_contract`, `ContractData`, `open_data`);
- the v1 analytics store: the sidecar `MANIFEST.json` next to `innova_analytics.duckdb` must say
  `"synthetic": true` (written by `seed-synthetic`); a missing marker counts as real
  (`readmodel.store.DataStore`, `importer.run`);
- the nightly runner: its export's `synthetic` flag, or the package it scores.

Only the manifest is read before the decision; nothing from the data itself is read or printed.
"""

import json
from pathlib import Path
from typing import Literal

from innova_agent.config import get_settings

Machine = Literal["laptop", "silver"]
MACHINES: tuple[Machine, ...] = ("laptop", "silver")
DEFAULT_MACHINE: Machine = "laptop"
MANIFEST = "MANIFEST.json"
CONTRACT_MANIFEST = Path("contract") / MANIFEST


class MachineLockError(RuntimeError):
    """A laptop tried to open data that is not marked synthetic. The message names the path
    only, never a value from the data."""


def current_machine() -> Machine:
    return get_settings().machine


def allows(machine: Machine, synthetic: bool | None) -> bool:
    """True when `machine` may open data whose synthetic marker is `synthetic` (None = no
    marker, which counts as real)."""
    return machine == "silver" or synthetic is True


def lock_message(path: Path, what: str) -> str:
    return (
        "this machine is set up as MACHINE=laptop and may only open synthetic data; "
        f"the {what} at {path} is marked real (or carries no synthetic marker). "
        "Set MACHINE=silver in .env on the silver Mac."
    )


def ensure_allowed(synthetic: bool | None, path: Path, what: str = "package") -> None:
    """Raise MachineLockError when the current machine may not open this data."""
    if not allows(current_machine(), synthetic):
        raise MachineLockError(lock_message(path, what))


def read_synthetic_flag(manifest: Path) -> bool | None:
    """The `synthetic` value of a manifest: True/False, or None when the file is missing,
    unreadable or carries no boolean flag. Reads only that one field."""
    try:
        loaded = json.loads(manifest.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    flag = loaded.get("synthetic") if isinstance(loaded, dict) else None
    return flag if isinstance(flag, bool) else None


def ensure_store_allowed(data_dir: Path) -> None:
    """The v1 analytics store of `data_dir` (marker: `data_dir/MANIFEST.json`)."""
    ensure_allowed(read_synthetic_flag(Path(data_dir) / MANIFEST), Path(data_dir), "data folder")


def ensure_package_allowed(data_dir: Path) -> None:
    """The contract package of `data_dir` (marker: `data_dir/contract/MANIFEST.json`)."""
    root = Path(data_dir) / CONTRACT_MANIFEST.parent
    ensure_allowed(read_synthetic_flag(root / MANIFEST), root, "contract package")
