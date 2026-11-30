# Shared (steps 1, 2, 8): one nightly at a time on an output root.
# Input -> output: <output_root>/.lock -> an exclusive lock held for the run, or a refusal.
# Called by: innova_agent/nightly/runner.py (run_nightly).
"""One run at a time: an exclusive, non-blocking lock on `<output_root>/.lock`.

A second nightly (cron plus a manual run) would fight over the extraction store's DuckDB lock or
swap `current` in a random order. The lock is taken before any step writes and is freed by the
operating system when the holder's file is closed, so a crashed or killed run never leaves a
stale lock. The file holds nothing; it is never deleted (deleting it would let two runs lock two
files). POSIX: `fcntl.flock`. Windows: `msvcrt.locking` on the file's first byte (locking a range
past the end of the file is allowed, so the empty file needs no content).
"""

import importlib
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_FILE = ".lock"


class RunLockedError(RuntimeError):
    """Another run holds the lock; the message names the path only."""


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":
        return _try_lock_windows(fd)
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        _unlock_windows(fd)
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)


# msvcrt is loaded by name: the module then type-checks, and its tests run, on POSIX too.
def _try_lock_windows(fd: int) -> bool:
    msvcrt = importlib.import_module("msvcrt")
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:  # another process holds the byte: the only refusal msvcrt reports
        return False
    return True


def _unlock_windows(fd: int) -> None:
    msvcrt = importlib.import_module("msvcrt")
    os.lseek(fd, 0, os.SEEK_SET)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `path` (created if missing) for the `with` block, or raise
    `RunLockedError` at once when another holder has it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not _try_lock(fd):
            raise RunLockedError(f"another run holds {path}; try again when it ends")
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)
