"""`current` as a symlink or a pointer file (steps/shared/stores/current.py), the Windows run lock
and file replace, and Windows path rules of the machine lock: Windows behaviour simulated on POSIX.
"""

import os
import sys
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from innova_agent.config import Settings, get_settings
from innova_agent.machine import _within
from innova_agent.nightly.runner import NightlyError, current_package, prune_packages, swap_current
from steps.shared.nightly.config import NightlyConfig
from steps.shared.stores import atomic, lock
from steps.shared.stores.current import (
    CurrentError,
    follow_pointer,
    link_form,
    pointer_file,
    read_current,
    resolve_data_dir,
    switch_current,
)


def _packages(root: Path, *names: str) -> list[Path]:
    out = []
    for name in names:
        (root / "packages" / name / "contract").mkdir(parents=True)
        out.append(root / "packages" / name)
    return out


@pytest.mark.parametrize(
    ("mode", "platform", "form"),
    [
        ("auto", "win32", "file"),
        ("auto", "darwin", "symlink"),
        ("auto", "linux", "symlink"),
        ("file", "linux", "file"),
        ("symlink", "win32", "symlink"),
    ],
)
def test_the_form_follows_the_setting_and_the_platform(mode: str, platform: str, form: str) -> None:
    assert link_form(mode, platform) == form  # type: ignore[arg-type]


def test_file_mode_writes_a_relative_posix_pointer(tmp_path: Path) -> None:
    a, b = _packages(tmp_path, "2025-01-01_a", "2025-01-02_b")
    link = tmp_path / "current"

    assert read_current(link) is None
    switch_current(link, a, "file")
    assert not link.exists() and not link.is_symlink()
    assert pointer_file(link).read_bytes() == b"packages/2025-01-01_a\n"  # LF, also on Windows
    assert read_current(link) == a.resolve()

    switch_current(link, b, "file")
    assert read_current(link) == b.resolve()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []  # no temp left


def test_symlink_mode_is_unchanged(tmp_path: Path) -> None:
    (a,) = _packages(tmp_path, "a")
    link = tmp_path / "current"
    switch_current(link, a, "symlink")
    assert link.is_symlink() and os.readlink(link) == os.path.join("packages", "a")
    assert read_current(link) == a.resolve() and not pointer_file(link).exists()


@pytest.mark.parametrize(("first", "second"), [("symlink", "file"), ("file", "symlink")])
def test_a_switch_removes_the_other_form(tmp_path: Path, first: str, second: str) -> None:
    a, b = _packages(tmp_path, "a", "b")
    link = tmp_path / "current"
    switch_current(link, a, first)  # type: ignore[arg-type]
    switch_current(link, b, second)  # type: ignore[arg-type]

    assert link.is_symlink() == (second == "symlink")
    assert pointer_file(link).exists() == (second == "file")
    assert read_current(link) == resolve_data_dir(link) == b.resolve()


@pytest.mark.parametrize("mode", ["symlink", "file"])
def test_a_real_folder_named_current_is_refused(tmp_path: Path, mode: str) -> None:
    (a,) = _packages(tmp_path, "a")
    (tmp_path / "current").mkdir()
    with pytest.raises(CurrentError, match="not a symlink"):
        switch_current(tmp_path / "current", a, mode)  # type: ignore[arg-type]
    assert (tmp_path / "current").is_dir() and not pointer_file(tmp_path / "current").exists()


@pytest.mark.parametrize("text", ["../elsewhere", "/abs/path", "", ".", "packages/../.."])
def test_a_pointer_that_leaves_its_root_is_refused(tmp_path: Path, text: str) -> None:
    root = tmp_path / "out"
    root.mkdir()
    pointer_file(root / "current").write_text(text, "utf-8")
    with pytest.raises(CurrentError, match="does not name a package folder"):
        read_current(root / "current")
    with pytest.raises(CurrentError):
        resolve_data_dir(root / "current")


def test_data_dir_follows_the_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = _packages(tmp_path, "a", "b")
    link = tmp_path / "current"
    switch_current(link, a, "file")
    monkeypatch.setenv("DATA_DIR", str(link))
    get_settings.cache_clear()
    assert get_settings().data_path() == a.resolve()

    switch_current(link, b, "file")  # the API resolves on every request: the new night shows
    assert get_settings().data_path() == b.resolve()
    assert follow_pointer(link) == b.resolve()


def test_other_paths_pass_unchanged(tmp_path: Path) -> None:
    plain = tmp_path / "pkg"
    assert follow_pointer(plain) == plain  # missing: the caller names it in its own message
    missing_current = tmp_path / "x" / "current"
    assert follow_pointer(missing_current) == missing_current  # no pointer yet
    pointer_file(tmp_path / "other").write_text("pkg", "utf-8")
    assert follow_pointer(tmp_path / "other") == tmp_path / "other"  # only `current` has one


# ---- the runner in file mode ---------------------------------------------------------------------
def _cfg(tmp_path: Path, keep: int = 2) -> NightlyConfig:
    return NightlyConfig.model_validate({"output_root": str(tmp_path), "keep_packages": keep})


def test_the_runner_switches_by_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CURRENT_LINK", "file")
    get_settings.cache_clear()
    cfg = _cfg(tmp_path)
    a, b, c = _packages(tmp_path, "2025-01-01_a", "2025-01-02_b", "2025-01-03_c")
    swap_current(cfg, a)

    assert not cfg.current.is_symlink() and current_package(cfg) == a.resolve()
    assert prune_packages(cfg) == 0  # the oldest is current
    swap_current(cfg, c)
    assert prune_packages(cfg) == 1 and not a.exists() and b.exists()
    assert current_package(cfg) == c.resolve()


def test_the_runner_refuses_a_real_current_folder(tmp_path: Path) -> None:
    (tmp_path / "current").mkdir()
    with pytest.raises(NightlyError, match="not a symlink"):
        current_package(_cfg(tmp_path))


def test_a_package_still_open_is_kept_for_the_next_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cfg = _cfg(tmp_path, keep=1)
    a, b = _packages(tmp_path, "a", "b")
    swap_current(cfg, b)

    def held(path: Path) -> None:  # Windows: a reader still has a file of the package open
        raise PermissionError(13, "in use")

    monkeypatch.setattr("innova_agent.nightly.runner.shutil.rmtree", held)
    assert prune_packages(cfg) == 0 and a.exists()
    assert "still open" in caplog.text


# ---- Windows: run lock and file replace ----------------------------------------------------------
class _FakeMsvcrt(SimpleNamespace):
    """msvcrt.locking on byte 0, per file (inode) across descriptors, like Windows."""

    LK_UNLCK, LK_NBLCK = 0, 2

    def __init__(self) -> None:
        super().__init__(held={})

    def locking(self, fd: int, mode: int, nbytes: int) -> None:
        assert nbytes == 1 and os.lseek(fd, 0, os.SEEK_CUR) == 0
        key = os.fstat(fd).st_ino
        if mode == self.LK_NBLCK:
            if key in self.held:
                raise PermissionError(13, "locked")
            self.held[key] = fd
        elif mode == self.LK_UNLCK:
            assert self.held.pop(key) == fd


def test_the_run_lock_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeMsvcrt()
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(lock.sys, "platform", "win32")
    path = tmp_path / lock.LOCK_FILE

    with lock.exclusive(path), pytest.raises(lock.RunLockedError), lock.exclusive(path):
        pass
    assert fake.held == {}
    with lock.exclusive(path):  # freed on exit
        assert len(fake.held) == 1


def test_replace_waits_for_a_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "new", tmp_path / "old"
    src.write_text("new", "utf-8")
    dst.write_text("old", "utf-8")
    real, calls = os.replace, []

    def busy_twice(a: Path, b: Path) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        real(a, b)

    monkeypatch.setattr(atomic.os, "replace", busy_twice)
    atomic.replace_file(src, dst, wait_s=0)
    assert dst.read_text("utf-8") == "new" and len(calls) == 3


def test_replace_raises_when_the_file_stays_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(a: Path, b: Path) -> None:
        raise PermissionError(13, "in use")

    monkeypatch.setattr(atomic.os, "replace", busy)
    with pytest.raises(PermissionError):
        atomic.replace_file(tmp_path / "a", tmp_path / "b", attempts=3, wait_s=0)


# ---- the machine profile and Windows paths -------------------------------------------------------
@pytest.mark.parametrize(("value", "machine"), [("server", "silver"), (" Server ", "silver")])
def test_machine_server_is_the_data_machine(value: str, machine: str) -> None:
    assert Settings(machine=value).machine == machine  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("path", "folder", "inside"),
    [
        (r"D:\InnovaData\pkg", r"d:\innovadata", True),  # case and drive letter case ignored
        (r"D:\InnovaData", r"D:\InnovaData", True),
        (r"D:\InnovaData2\pkg", r"D:\InnovaData", False),  # a prefix is not a parent
        (r"E:\InnovaData\pkg", r"D:\InnovaData", False),  # another drive
        (r"\\srv\share\InnovaData\pkg", r"\\SRV\share\InnovaData", True),  # UNC
        (r"\\srv\share\InnovaData\pkg", r"D:\InnovaData", False),
    ],
)
def test_windows_paths_in_the_real_data_root(path: str, folder: str, inside: bool) -> None:
    assert _within(PureWindowsPath(path), PureWindowsPath(folder)) is inside
