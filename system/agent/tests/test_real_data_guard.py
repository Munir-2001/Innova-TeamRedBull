"""The real-data guard (`scripts/check_no_real_data.py`), table-driven.

Every blocked sample is assembled from parts at run time, so this file itself carries no value
the guard would block (it is scanned like any other tracked file). No real data is involved:
the samples are invented and only have the shape of real codes.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_no_real_data.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_no_real_data", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_no_real_data"] = module
    spec.loader.exec_module(module)
    return module


guard = _load()
REGISTRY = frozenset({"1901" + "0001", "O20250000" + "1370"})
ACCOUNT = "1987" + "6543"  # invented, not in the registry
ORDER = "O20241234" + "5678"


def _rules(text: str, path: str = "system/agent/src/x.py") -> list[str]:
    return [f.rule for f in guard.check_file(path, text.encode(), REGISTRY)]


# ---- each pattern is blocked ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "rule"),
    [
        (f'supplier = "{ACCOUNT}"', "8-digit account number"),
        (f"account {ACCOUNT},12", "8-digit account number"),
        (f"order {ORDER} /3", "order code"),
        (f"order {ORDER}", "order code"),
        ("H20250009" + "8765", "order code"),
        ("r20250009" + "8765 /1", "order code"),  # lower case is still a code
        ("mario.rossi" + "@" + "fornitore.it", "email address"),
        ("a" + "@" + "innova.com", "email address"),
        ("path /Us" + "ers/mario/InnovaData/x", "absolute /Users/ path"),
        ("DATA_DIR=/Us" + "ers/o'neil/data", "absolute /Users/ path"),
        ("from FORNI" + "TORE_1234 at noon", "anonymised sender token"),
        ("CLIEN" + "TE_0042", "anonymised sender token"),
    ],
)
def test_each_pattern_is_blocked(text: str, rule: str) -> None:
    rules = _rules(text)
    assert len(rules) == 1 and rules[0].startswith(rule), rules


# ---- each placeholder passes ------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        'supplier = "1901' + '0001"',  # in the registry
        "O20250000" + "1370 /25",  # registered order code, with its line
        "20251231",  # a calendar date
        "format `9999" + "9999`",  # one repeated digit
        "0000" + "0000",
        "1234567",  # 7 digits: not an account
        "123456789",  # 9 digits
        "v1.2" + "0251231",  # part of a version
        "sha a1b2" + "3456789c",  # inside a hash
        "you" + "@" + "innova.example",
        "x" + "@" + "supplier-a.example.test",
        "anon" + "@" + "redacted.invalid",
        "ci" + "@" + "example.com",
        "dev" + "@" + "mail.example.org",
        "/Us" + "ers/<you>/innova-data",
        "/Us" + "ers/$USER/x",
        "an absolute /Us" + "ers/ path",
        "/Us" + "ers/… paths",
        "~/InnovaData/contract_real_v3c",
        "FORNI" + "TORE_xxxx" + "@redacted.invalid",
        'f"FORNI' + 'TORE_{self.account[-4:]}"',
        "O2025" + "000123",  # too short for an order code
    ],
)
def test_placeholders_pass(text: str) -> None:
    assert _rules(text) == []


# ---- data files -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "blocked"),
    [
        ("data/po_lines.parquet", True),
        ("system/agent/var/innova_analytics.duckdb", True),
        ("exports/lines.csv", True),
        ("mail/purchasing.mbox", True),
        ("docs/sheet.xlsx", True),
        ("results/sub/x.csv", True),  # only the top level of results/
        ("results/supplier_scorecard.csv", False),  # the 3 Nov team exception
        ("results/summary.json", False),
        ("system/agent/tests/fixtures/tiny.csv", False),
        ("steps/s03_po_line/tests/fixtures/x.parquet", False),
        ("system/agent/src/x.py", False),
    ],
)
def test_data_files(path: str, blocked: bool) -> None:
    rules = [f.rule for f in guard.check_file(path, b"a,b\n", REGISTRY)]
    assert ("data file outside tests/fixtures/ and results/" in rules) is blocked


def test_the_results_pack_content_is_not_scanned() -> None:
    assert guard.check_file("results/x.csv", f"{ACCOUNT},1\n".encode(), REGISTRY) == []


def test_a_code_in_a_file_name_is_blocked() -> None:
    rules = [f.rule for f in guard.check_file(f"docs/{ORDER}.md", b"", REGISTRY)]
    assert rules == ["file name: order code (O/H/R + year + 8 digits)"]


def test_binary_content_is_not_scanned() -> None:
    assert guard.check_file("system/web/public/a.png", b"\0" + ACCOUNT.encode(), REGISTRY) == []


def test_findings_never_show_the_value() -> None:
    findings = guard.check_file("a.md", f"x\n{ACCOUNT} {ORDER}\n".encode(), REGISTRY)
    assert [f.line for f in findings] == [2, 2]
    assert all(ACCOUNT not in str(f) and ORDER not in str(f) for f in findings)


def test_registry_reads_codes_and_skips_comments(tmp_path: Path) -> None:
    file = tmp_path / "codes.txt"
    file.write_text("# header\n1901" + "0001  # where\n\no20250000" + "1370\n", "utf-8")
    assert guard.load_registry(file) == REGISTRY
    assert guard.load_registry(tmp_path / "missing.txt") == frozenset()


# ---- the modes, on a scratch git repo ------------------------------------------------------------
def _git(repo: Path, *args: str) -> None:
    command = ["git", "-C", str(repo), *args]  # fixed git arguments, no shell
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603


def test_staged_mode_reads_the_index(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "ok.md").write_text("fine\n", "utf-8")
    (tmp_path / "bad.md").write_text(f"{ACCOUNT}\n", "utf-8")
    _git(tmp_path, "add", "ok.md", "bad.md")
    (tmp_path / "bad.md").write_text("fixed only in the work tree\n", "utf-8")
    staged = dict(guard.staged_files(tmp_path))
    assert set(staged) == {"ok.md", "bad.md"}
    assert [f.path for f in guard.run(staged.items(), REGISTRY)] == ["bad.md"]


def test_all_mode_reads_tracked_files_only(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "tracked.md").write_text("fine\n", "utf-8")
    (tmp_path / "untracked.md").write_text(f"{ACCOUNT}\n", "utf-8")
    _git(tmp_path, "add", "tracked.md")
    assert [name for name, _ in guard.tracked_files(tmp_path)] == ["tracked.md"]


@pytest.mark.parametrize(("content", "code"), [("fine\n", 0), (f"{ORDER}\n", 1)])
def test_main_on_given_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str, code: int
) -> None:
    file = tmp_path / "f.md"
    file.write_text(content, "utf-8")
    assert guard.main([str(file)]) == code
    assert ORDER not in capsys.readouterr().err


def test_main_needs_exactly_one_mode() -> None:
    with pytest.raises(SystemExit):
        guard.main(["--all", "--staged"])


def test_the_repo_passes() -> None:
    """CI mode over every tracked file: the current tree carries no real-data pattern."""
    assert guard.main(["--all"]) == 0
