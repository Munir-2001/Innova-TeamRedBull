# Shared (steps 1, 2, 3, 8): the originals registry: checksums of the files we must never change.
# Input -> output: file paths -> REGISTRY.json entries (path, bytes, sha256, class); a registry
#   -> the list of problems (missing file, size or checksum mismatch).
# Called by: innova_agent/originals_cli.py; the nightly runner later (not wired).
"""Originals registry (audit 5, rule 1).

`REGISTRY.json` = {"version": 1, "files": [{"path", "bytes", "sha256", "class"}, …]}, paths
absolute. `register` adds files (a path already registered with other content is refused unless
`replace=True`, so a changed original is never silently re-blessed); `verify` re-hashes every
file and returns the problems, an empty list when all match. Files are hashed in 8 MiB chunks,
so multi-GB originals never sit in memory. The registry is written atomically (temp + rename).
"""

import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REGISTRY_VERSION = 1
CHUNK = 8 * 1024 * 1024
DEFAULT_CLASS = "original"


class RegistryError(RuntimeError):
    """The registry is unreadable, or a register call would overwrite a different checksum."""


@dataclass(frozen=True)
class Problem:
    path: str
    kind: str  # missing | mismatch
    detail: str  # "size" or "sha256"; empty for missing


def sha256_file(path: Path, chunk: int = CHUNK) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def entry(path: Path, file_class: str = DEFAULT_CLASS) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    return {
        "path": str(resolved),
        "bytes": resolved.stat().st_size,
        "sha256": sha256_file(resolved),
        "class": file_class,
    }


def load(registry: Path) -> list[dict[str, Any]]:
    """The registry's entries; an absent file is an empty registry."""
    if not registry.exists():
        return []
    try:
        data = json.loads(registry.read_text("utf-8"))
    except ValueError as exc:
        raise RegistryError(f"registry is not valid JSON: {registry}") from exc
    if not isinstance(data, dict) or data.get("version") != REGISTRY_VERSION:
        raise RegistryError(f"registry version must be {REGISTRY_VERSION}: {registry}")
    files = data.get("files")
    if not isinstance(files, list):
        raise RegistryError(f"registry has no file list: {registry}")
    return files


def _save(registry: Path, files: list[dict[str, Any]]) -> None:
    registry.parent.mkdir(parents=True, exist_ok=True)
    tmp = registry.with_name(registry.name + ".tmp")
    body = {"version": REGISTRY_VERSION, "files": sorted(files, key=lambda f: f["path"])}
    tmp.write_text(json.dumps(body, indent=2) + "\n", "utf-8")
    os.replace(tmp, registry)


def register(
    registry: Path,
    paths: Sequence[Path],
    file_class: str = DEFAULT_CLASS,
    *,
    replace: bool = False,
) -> list[dict[str, Any]]:
    """Hash `paths` and add them to `registry`; returns the new or confirmed entries."""
    files = {f["path"]: f for f in load(registry)}
    added = [entry(p, file_class) for p in paths]
    for new in added:
        old = files.get(new["path"])
        if old and old["sha256"] != new["sha256"] and not replace:
            raise RegistryError(
                f"already registered with a different checksum: {new['path']} "
                "(verify first; use replace only for a deliberate new original)"
            )
        files[new["path"]] = new
    _save(registry, list(files.values()))
    return added


def verify(registry: Path) -> list[Problem]:
    """Re-hash every registered file; [] when all are present and unchanged."""
    problems: list[Problem] = []
    for f in load(registry):
        path = Path(f["path"])
        if not path.is_file():
            problems.append(Problem(f["path"], "missing", ""))
        elif path.stat().st_size != f["bytes"]:
            problems.append(Problem(f["path"], "mismatch", "size"))
        elif sha256_file(path) != f["sha256"]:
            problems.append(Problem(f["path"], "mismatch", "sha256"))
    return problems
