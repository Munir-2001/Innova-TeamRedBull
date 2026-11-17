"""Real-data guard: fail when files headed for git look like real Innova data.

Run by the pre-commit hook (`.githooks/pre-commit`, installed by `make hooks`) on the staged
files, and by CI (`.github/workflows/docs-check.yml`) on the whole tracked tree:

    python3 system/agent/scripts/check_no_real_data.py --staged   # pre-commit: the index
    python3 system/agent/scripts/check_no_real_data.py --all      # CI: every tracked file
    python3 system/agent/scripts/check_no_real_data.py PATH ...   # these files

Standard library only, Python 3.9+ (the macOS system python3 runs the hook).

What it blocks (docs/reference/decisions.md, "Real data on this laptop", 11 Nov 2026):
- data files (parquet, duckdb, csv, mbox, ...) outside a `tests/fixtures/` folder and outside
  the results pack (`results/*.csv|json`, team decision of 3 Nov, aggregates only);
- absolute `/Users/<name>` paths (placeholders such as `/Users/<you>` pass);
- 8-digit numbers (supplier accounts) and order codes (O/H/R + year + 8 digits, optional
  ` /line`) unless the value is a calendar date (YYYYMMDD), one repeated digit (a format
  placeholder) or listed in the synthetic-code registry `synthetic_codes.txt` next to this file;
- email addresses, unless the domain is reserved for examples (RFC 2606 / 6761: `.example`,
  `.test`, `.invalid`, `.localhost`, `example.com|net|org`);
- the anonymised sender tokens `FORNITORE_<digits>` / `CLIENTE_<digits>` (the placeholder
  `FORNITORE_xxxx` and code templates such as `FORNITORE_{...}` pass).

It prints the file, the line and the rule only, never the matched value: the guard itself must
not echo real data into a terminal, a CI log or a PR.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
REGISTRY = HERE / "synthetic_codes.txt"
REGISTRY_PATH = "system/agent/scripts/synthetic_codes.txt"

DATA_SUFFIXES = (
    ".parquet", ".duckdb", ".duckdb.wal", ".csv", ".tsv", ".mbox", ".eml", ".msg", ".pst",
    ".xls", ".xlsx", ".xlsm", ".sqlite", ".sqlite3", ".db", ".feather", ".arrow",
)  # fmt: skip
# Files whose content is not scanned, each for a stated reason (no broad path allow-list):
# the registry is the allow-list itself; lockfiles are written by uv/pnpm (hashes, versions);
# the results pack is the team's aggregates exception (3 Nov), kept exactly as .gitignore has it.
UNSCANNED = (REGISTRY_PATH, "system/agent/uv.lock", "system/web/pnpm-lock.yaml")
RESERVED_EMAIL_TLDS = (".example", ".test", ".invalid", ".localhost")
RESERVED_EMAIL_DOMAINS = ("example.com", "example.net", "example.org")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int  # 0 = the file name or the file type
    rule: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}"


def in_results_pack(path: str) -> bool:
    """`/results/*.csv` and `/results/*.json` only (the .gitignore exception, 3 Nov)."""
    parts = PurePosixPath(path).parts
    return len(parts) == 2 and parts[0] == "results" and parts[1].endswith((".csv", ".json"))


def in_test_fixtures(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(parts[i : i + 2] == ("tests", "fixtures") for i in range(len(parts) - 1))


def is_data_file(path: str) -> bool:
    return path.lower().endswith(DATA_SUFFIXES)


def load_registry(path: Path = REGISTRY) -> frozenset[str]:
    """The synthetic codes the repo may carry: one per line, `#` starts a comment."""
    try:
        text = path.read_text("utf-8")
    except OSError:
        return frozenset()
    codes = (line.split("#", 1)[0].strip().upper() for line in text.splitlines())
    return frozenset(code for code in codes if code)


def is_calendar_date(digits: str) -> bool:
    try:
        day = date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))
    except ValueError:
        return False
    return 1990 <= day.year <= 2039


def account_allowed(value: str, registry: frozenset[str]) -> bool:
    return value in registry or len(set(value)) == 1 or is_calendar_date(value)


def email_allowed(domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    if domain.endswith(RESERVED_EMAIL_TLDS):
        return True
    return any(domain == d or domain.endswith("." + d) for d in RESERVED_EMAIL_DOMAINS)


ACCOUNT = re.compile(r"(?<![0-9A-Za-z_.])\d{8}(?![0-9A-Za-z_])")
ORDER = re.compile(r"(?<![0-9A-Za-z_])([OHRohr](?:19|20)\d{2}\d{8})(?:\s?/\s?\d{1,4})?(?![0-9])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
# A user name right after `/Users/`; `/Users/<you>`, `/Users/$USER`, `/Users/…` and prose pass.
USER_PATH = re.compile(r"/Users/(?=[A-Za-z0-9_][A-Za-z0-9_.'-]*)")
ANON_TOKEN = re.compile(r"(?<![A-Za-z])(?:FORNITORE|CLIENTE)_\d", re.IGNORECASE)

Rule = Callable[[str, frozenset[str]], bool]  # (line, registry) -> True when the line is blocked


def _accounts(line: str, registry: frozenset[str]) -> bool:
    return any(not account_allowed(m.group(0), registry) for m in ACCOUNT.finditer(line))


def _orders(line: str, registry: frozenset[str]) -> bool:
    return any(m.group(1).upper() not in registry for m in ORDER.finditer(line))


def _emails(line: str, _registry: frozenset[str]) -> bool:
    return any(not email_allowed(m.group(1)) for m in EMAIL.finditer(line))


def _user_paths(line: str, _registry: frozenset[str]) -> bool:
    return USER_PATH.search(line) is not None


def _anon_tokens(line: str, _registry: frozenset[str]) -> bool:
    return ANON_TOKEN.search(line) is not None


RULES: tuple[tuple[str, Rule], ...] = (
    ("absolute /Users/ path", _user_paths),
    ("8-digit account number", _accounts),
    ("order code (O/H/R + year + 8 digits)", _orders),
    ("email address (non-example domain)", _emails),
    ("anonymised sender token FORNITORE_/CLIENTE_", _anon_tokens),
)


def scan_text(path: str, text: str, registry: frozenset[str]) -> list[Finding]:
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        found.extend(Finding(path, number, name) for name, rule in RULES if rule(line, registry))
    return found


def check_file(path: str, content: bytes, registry: frozenset[str]) -> list[Finding]:
    """Every finding for one file headed for git (`path` relative to the repo, POSIX)."""
    found = [Finding(path, 0, f"file name: {f.rule}") for f in scan_text(path, path, registry)]
    if is_data_file(path) and not in_test_fixtures(path) and not in_results_pack(path):
        found.append(Finding(path, 0, "data file outside tests/fixtures/ and results/"))
    if path in UNSCANNED or in_results_pack(path) or b"\0" in content[:8192]:
        return found
    return found + scan_text(path, content.decode("utf-8", errors="replace"), registry)


# ---- where the files come from -------------------------------------------------------------------
def _git(root: Path, *args: str) -> bytes:
    command = ["git", "-C", str(root), *args]  # fixed git arguments, no shell
    return subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603


def repo_root() -> Path:
    return Path(_git(HERE, "rev-parse", "--show-toplevel").decode().strip())


def staged_files(root: Path) -> Iterator[tuple[str, bytes]]:
    """Added, copied, modified or renamed files, with their content as staged (the index)."""
    names = _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    for name in filter(None, names.decode().split("\0")):
        yield name, _git(root, "show", f":{name}")


def tracked_files(root: Path) -> Iterator[tuple[str, bytes]]:
    for name in filter(None, _git(root, "ls-files", "-z").decode().split("\0")):
        file = root / name
        if file.is_file() and not file.is_symlink():
            yield name, file.read_bytes()


def given_files(root: Path, paths: Iterable[str]) -> Iterator[tuple[str, bytes]]:
    for raw in paths:
        file = Path(raw).resolve()
        try:
            name = file.relative_to(root.resolve()).as_posix()
        except ValueError:
            name = Path(raw).as_posix()
        yield name, file.read_bytes()


def run(files: Iterable[tuple[str, bytes]], registry: frozenset[str]) -> list[Finding]:
    return [f for name, content in files for f in check_file(name, content, registry)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--staged", action="store_true", help="the staged files (pre-commit)")
    parser.add_argument("--all", action="store_true", help="every tracked file (CI)")
    parser.add_argument("paths", nargs="*", help="these files")
    args = parser.parse_args(argv)
    if sum((args.staged, args.all, bool(args.paths))) != 1:
        parser.error("give exactly one of --staged, --all or file paths")
    root = repo_root()
    if args.staged:
        files: Iterable[tuple[str, bytes]] = staged_files(root)
    elif args.all:
        files = tracked_files(root)
    else:
        files = given_files(root, args.paths)
    findings = run(files, load_registry())
    for finding in findings:
        print(finding, file=sys.stderr)
    if findings:
        print(
            f"real-data guard: {len(findings)} finding(s), values not shown. Real Innova data "
            "stays in ~/InnovaData; synthetic codes go in " + REGISTRY_PATH + " (CLAUDE.md).",
            file=sys.stderr,
        )
        return 1
    print("real-data guard: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
