# Shared (steps 1, 2, 8): one nightly at a time on an output root.
# Input -> output: <output_root>/.lock -> an exclusive lock held for the run, or a refusal.
# Called by: innova_agent/nightly/runner.py (run_nightly).
"""One run at a time: an exclusive, non-blocking `fcntl.flock` on `<output_root>/.lock`.

A second nightly (cron plus a manual run) would fight over the extraction store's DuckDB lock or
swap `current` in a random order. The lock is taken before any step writes and is freed by the
kernel when the holder's file is closed, so a crashed or killed run never leaves a stale lock.
The file holds nothing; it is never deleted (deleting it would let two runs lock two files).
POSIX only (the data machine and the laptops are macOS / Linux).
"""

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_FILE = ".lock"


class RunLockedError(RuntimeError):
    """Another run holds the lock; the message names the path only."""


@contextmanager
def exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `path` (created if missing) for the `with` block, or raise
    `RunLockedError` at once when another holder has it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunLockedError(f"another run holds {path}; try again when it ends") from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
