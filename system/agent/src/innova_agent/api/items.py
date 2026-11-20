"""Item descriptions for the screens: `$DATA_DIR/reference/items.parquet` (`item`, `description`),
the item reference the read model already names (`readmodel.store.REFERENCE_ITEMS`).

Reference data, as-of agnostic and optional: no file (the synthetic package, an export without
it) = no description, the screens show the code alone. Read once per file version; a response
carries only the descriptions of the codes it shows. Never logged.
"""

import threading
from collections.abc import Iterable
from pathlib import Path

import duckdb

from innova_agent.readmodel.store import REFERENCE_ITEMS
from steps.shared.data.base import norm

_lock = threading.Lock()
_cache: dict[tuple[str, float], dict[str, str]] = {}


def _load(path: Path) -> dict[str, str]:
    with duckdb.connect(":memory:") as con:
        rows = con.execute(
            "SELECT item, description FROM read_parquet(?) "
            "WHERE item IS NOT NULL AND description IS NOT NULL",
            [str(path)],
        ).fetchall()
    return {norm(str(item)) or "": str(text) for item, text in rows}


def item_descriptions(data_dir: Path) -> dict[str, str]:
    """Every description of the item reference by normalised code (`upper(trim())`); empty
    when the file is missing. Cached per path and modification time."""
    path = Path(data_dir) / REFERENCE_ITEMS
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    key = (str(path), stamp)
    with _lock:
        found = _cache.get(key)
        if found is None:
            found = _load(path)
            _cache.clear()  # one version at a time: the old one is never read again
            _cache[key] = found
    return found


def describe(data_dir: Path, codes: Iterable[str | None]) -> dict[str, str]:
    """The descriptions of `codes` (None skipped), keyed by the code as given."""
    known = item_descriptions(data_dir)
    if not known:
        return {}
    out: dict[str, str] = {}
    for code in codes:
        if code is not None and code not in out:
            text = known.get(norm(code) or "")
            if text is not None:
                out[code] = text
    return out
