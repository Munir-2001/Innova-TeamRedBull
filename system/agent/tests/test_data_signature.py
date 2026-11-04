"""The data-version signature tracks exactly the files DataStore reads."""

import os
import shutil
from pathlib import Path

from innova_agent.readmodel.store import signature
from tests import test_ui_api as base

data_dir = base.data_dir


def test_signature_tracks_only_data_files(data_dir: Path, tmp_path: Path) -> None:
    copy = tmp_path / "data"
    shutil.copytree(data_dir, copy)
    before = signature(copy)
    (copy / "unrelated.parquet").write_bytes(b"x")
    (copy / "emails" / "old_copy.parquet").write_bytes(b"x")
    assert signature(copy) == before
    notes = copy / "emails" / "email_llm_notes.parquet"
    os.utime(notes, (notes.stat().st_atime, notes.stat().st_mtime + 10))
    assert signature(copy) != before
    notes.unlink()  # a file vanishing mid-replacement must not raise
    assert dict(signature(copy))["emails/email_llm_notes.parquet"] == -1.0
