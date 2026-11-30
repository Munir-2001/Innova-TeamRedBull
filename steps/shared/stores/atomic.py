# Shared (steps 1, 3): replace a file that readers may hold open, also on Windows.
# Input -> output: a finished temporary file -> the target file, replaced atomically.
# Called by: steps/shared/stores/current.py, steps/s01_email_in/listener_store.py.
"""`replace_file`: `os.replace` that waits out a reader on Windows.

On POSIX a rename over an open file always succeeds. On Windows it fails with PermissionError
while another process has the target open without delete sharing (Python's `open` and many
libraries), e.g. the API reading `current.txt` or the listener's `published/VERSION` at that
moment. Such reads take milliseconds, so the rename is tried again for about a second before the
error is raised (never swallowed).
"""

import os
import time
from pathlib import Path

ATTEMPTS = 20
WAIT_S = 0.05


def replace_file(src: Path, dst: Path, attempts: int = ATTEMPTS, wait_s: float = WAIT_S) -> None:
    """`os.replace(src, dst)`, retried on PermissionError (`attempts` tries, `wait_s` apart)."""
    for attempt in range(1, attempts + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts:
                raise
            time.sleep(wait_s)
