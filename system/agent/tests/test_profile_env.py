"""The machine-profile reader for the Makefile (`scripts/profile_env.py`), table-driven."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
EXAMPLE = Path(__file__).resolve().parents[3] / "profiles" / "local.example.yaml"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("profile_env", SCRIPTS / "profile_env.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["profile_env"] = module
    spec.loader.exec_module(module)
    return module


profile_env = _load()
HOME = str(Path.home())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("MACHINE: local\n", {"MACHINE": "local"}),
        ("# c\n\nDATA_DIR: ~/InnovaData/x  # note\n", {"DATA_DIR": f"{HOME}/InnovaData/x"}),
        ('LLM_PROVIDER: "fake"\n', {"LLM_PROVIDER": "fake"}),
        ("REAL_DATA_ROOT: /srv/real\n", {"REAL_DATA_ROOT": "/srv/real"}),
        ("", {}),
    ],
)
def test_parse(text: str, expected: dict[str, str]) -> None:
    assert profile_env.parse(text) == expected


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("FOO: bar\n", "unknown key FOO"),
        ("DATA_DIR: ~/a b\n", "spaces or special characters"),
        ("DATA_DIR: $(shell rm -rf x)\n", "spaces or special characters"),
        ("DATA_DIR: a;b\n", "spaces or special characters"),
        ("MACHINE: black\n", "MACHINE must be one of"),
        ("nightly:\n  output_root: /x\n", "expected `KEY: value`"),
        ("data_dir: /x\n", "expected `KEY: value`"),
    ],
)
def test_parse_refuses(text: str, problem: str) -> None:
    with pytest.raises(profile_env.ProfileError, match=problem):
        profile_env.parse(text)


def test_the_example_profile_is_local_on_innova_data_with_the_fake_llm() -> None:
    settings = profile_env.parse(EXAMPLE.read_text("utf-8"))
    assert settings["MACHINE"] == "local" and settings["LLM_PROVIDER"] == "fake"
    root = settings["REAL_DATA_ROOT"]
    assert root == f"{HOME}/InnovaData"
    assert all(settings[k].startswith(root + "/") for k in ("DATA_DIR", "NIGHTLY_CONFIG"))


@pytest.mark.parametrize(("content", "code"), [("MACHINE: local\n", 0), ("FOO: x\n", 2)])
def test_main(tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str, code: int) -> None:
    profile = tmp_path / "local.yaml"
    profile.write_text(content, "utf-8")
    assert profile_env.main([str(profile)]) == code
    out = capsys.readouterr()
    assert (out.out.strip() == "MACHINE=local") if code == 0 else "unknown key" in out.err


def test_main_usage_and_missing_file(tmp_path: Path) -> None:
    assert profile_env.main([]) == 2
    assert profile_env.main([str(tmp_path / "missing.yaml")]) == 2
