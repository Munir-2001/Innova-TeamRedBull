"""Originals registry (steps/shared/stores/originals.py) and its CLI, on temp files only."""

import json
from pathlib import Path

import pytest

from innova_agent.cli import main
from steps.shared.stores import originals


def _files(tmp_path: Path) -> list[Path]:
    a = tmp_path / "data" / "a.parquet"
    b = tmp_path / "data" / "b.duckdb"
    a.parent.mkdir()
    a.write_bytes(b"synthetic parquet bytes")
    b.write_bytes(bytes(range(256)) * 50)
    return [a, b]


def test_register_then_verify_ok(tmp_path: Path) -> None:
    reg = tmp_path / "originals" / "REGISTRY.json"
    a, b = _files(tmp_path)
    added = originals.register(reg, [a, b], "erp")
    assert [e["class"] for e in added] == ["erp", "erp"]
    data = json.loads(reg.read_text())
    assert data["version"] == 1
    assert {f["path"] for f in data["files"]} == {str(a.resolve()), str(b.resolve())}
    assert originals.verify(reg) == []


def test_chunked_hash_matches_whole_file(tmp_path: Path) -> None:
    _a, b = _files(tmp_path)
    assert originals.sha256_file(b, chunk=7) == originals.sha256_file(b)


def test_one_changed_byte_reported(tmp_path: Path) -> None:
    reg = tmp_path / "REGISTRY.json"
    a, b = _files(tmp_path)
    originals.register(reg, [a, b])
    raw = bytearray(b.read_bytes())
    raw[100] ^= 1
    b.write_bytes(bytes(raw))
    assert originals.verify(reg) == [originals.Problem(str(b.resolve()), "mismatch", "sha256")]


def test_size_change_and_missing_file_reported(tmp_path: Path) -> None:
    reg = tmp_path / "REGISTRY.json"
    a, b = _files(tmp_path)
    originals.register(reg, [a, b])
    a.write_bytes(a.read_bytes() + b"!")
    b.unlink()
    problems = {(p.path, p.kind, p.detail) for p in originals.verify(reg)}
    assert problems == {
        (str(a.resolve()), "mismatch", "size"),
        (str(b.resolve()), "missing", ""),
    }


def test_reregister_changed_file_refused_unless_replace(tmp_path: Path) -> None:
    reg = tmp_path / "REGISTRY.json"
    a, _b = _files(tmp_path)
    originals.register(reg, [a])
    originals.register(reg, [a])  # same content: fine
    a.write_bytes(b"other bytes")
    with pytest.raises(originals.RegistryError, match="different checksum"):
        originals.register(reg, [a])
    assert originals.verify(reg)[0].kind == "mismatch"
    originals.register(reg, [a], replace=True)
    assert originals.verify(reg) == []


def test_bad_registry_refused(tmp_path: Path) -> None:
    reg = tmp_path / "REGISTRY.json"
    reg.write_text("{not json")
    with pytest.raises(originals.RegistryError):
        originals.verify(reg)
    reg.write_text(json.dumps({"version": 9, "files": []}))
    with pytest.raises(originals.RegistryError, match="version"):
        originals.load(reg)


def test_cli_register_and_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reg = tmp_path / "REGISTRY.json"
    a, b = _files(tmp_path)
    assert main(["originals", "register", "--registry", str(reg), str(a), str(b)]) == 0
    assert main(["originals", "verify", "--registry", str(reg)]) == 0
    assert "2 of 2 original(s) ok" in capsys.readouterr().out
    b.unlink()
    assert main(["originals", "verify", "--registry", str(reg)]) == 1
    captured = capsys.readouterr()
    assert "1 of 2 original(s) ok" in captured.out
    assert "missing" in captured.err
    assert main(["originals", "verify", "--registry", str(tmp_path / "none.json")]) == 1
