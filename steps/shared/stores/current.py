# Shared (steps 1, 2, 3, 8): the `current` package of an output root (symlink or pointer file).
# Input -> output: an output root and a package folder -> `current` switched to it; a DATA_DIR
#   ending in `current` -> the package folder it points at.
# Called by: innova_agent/nightly/runner.py, innova_agent/connections/export_job.py,
#   innova_agent/config.py (Settings.data_path), innova_agent/listener/service.py.
"""`current`: which package of an output root the app reads (its DATA_DIR).

Two forms, read the same way everywhere:

- `symlink` (macOS / Linux): `<root>/current -> packages/<run_id>`, a relative symlink switched by
  `os.replace` of a fresh symlink (atomic on POSIX). A directory junction made by hand on Windows
  is read like a symlink.
- `file` (Windows, where a symlink needs admin rights or Developer Mode): `<root>/current.txt`
  holds one line, the package folder relative to the root with `/` separators
  (`packages/<run_id>`), switched by `os.replace` of a fresh file (an NTFS rename, atomic). A
  directory junction is not used: `os.replace` cannot put one over another, so its switch would
  leave a moment with no `current`.

`auto` (the default, setting CURRENT_LINK) is `file` on Windows and `symlink` elsewhere. A
switch removes the other form, so a root moved from one to the other never keeps a stale one.
A real folder named `current` is never replaced. A pointer that leaves its root is refused.
"""

import os
import sys
import uuid
from pathlib import Path
from typing import Literal

from steps.shared.stores.atomic import replace_file

CURRENT = "current"
POINTER_SUFFIX = ".txt"
CurrentLink = Literal["auto", "symlink", "file"]


class CurrentError(RuntimeError):
    """`current` cannot be read or switched; the message names the path only."""


def link_form(mode: CurrentLink, platform: str = sys.platform) -> Literal["symlink", "file"]:
    """The form a switch writes: `auto` = `file` on Windows, else `symlink`."""
    if mode == "auto":
        return "file" if platform == "win32" else "symlink"
    return mode


def pointer_file(link: Path) -> Path:
    """`<root>/current` -> `<root>/current.txt`."""
    return link.with_name(link.name + POINTER_SUFFIX)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _read_pointer(pointer: Path) -> Path | None:
    try:
        text = pointer.read_text("utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CurrentError(f"{pointer} cannot be read ({type(exc).__name__})") from None
    root = pointer.parent.resolve()
    target = (root / text).resolve() if text else root
    if not text or Path(text).is_absolute() or not target.is_relative_to(root) or target == root:
        raise CurrentError(f"{pointer} does not name a package folder inside {root}")
    return target


def read_current(link: Path) -> Path | None:
    """The package `link` (`<root>/current`) points at, resolved; None when there is none yet.
    A symlink or junction wins over a pointer file (the switch removes the other form)."""
    if _is_link(link):
        return link.resolve() if link.exists() else None
    if link.exists():
        raise CurrentError(f"{link} exists and is not a symlink; refusing to use it as current")
    target = _read_pointer(pointer_file(link))
    return target if target is not None and target.is_dir() else None


def switch_current(link: Path, package: Path, mode: CurrentLink = "auto") -> None:
    """Point `link` at `package` atomically, in the form `mode` asks for, and remove the other."""
    read_current(link)  # refuses a real folder named `current` and a bad pointer
    root = link.parent
    relative = os.path.relpath(package, root)
    if link_form(mode) == "symlink":
        tmp = root / f".{link.name}.{uuid.uuid4().hex}"
        os.symlink(relative, tmp)
        os.replace(tmp, link)
        pointer_file(link).unlink(missing_ok=True)
        return
    tmp = root / f".{link.name}.{uuid.uuid4().hex}{POINTER_SUFFIX}"
    tmp.write_bytes((Path(relative).as_posix() + "\n").encode("utf-8"))
    replace_file(tmp, pointer_file(link))
    if link.is_junction():  # the old form: the pointer is already in place, so no gap
        os.rmdir(link)  # removes the junction only, never the package behind it
    elif link.is_symlink():
        link.unlink()


def follow_pointer(path: Path) -> Path:
    """`<root>/current` in the pointer form -> its package folder; any other path unchanged
    (also a missing pointer, so the caller's own 'not found' message names the path)."""
    data_dir = Path(path).expanduser()
    if data_dir.name == CURRENT and not data_dir.exists() and not _is_link(data_dir):
        target = _read_pointer(pointer_file(data_dir))
        if target is not None:
            return target
    return data_dir


def resolve_data_dir(path: Path) -> Path:
    """DATA_DIR as the app opens it: `<root>/current` (either form) -> its package folder,
    anything else -> the path, every symlink followed."""
    return follow_pointer(path).resolve()
