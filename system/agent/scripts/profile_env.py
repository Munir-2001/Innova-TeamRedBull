"""Read a machine profile (`profiles/<name>.yaml`) for the Makefile: `KEY=value` tokens.

The profile is a flat YAML mapping of settings with the names of `.env` (see
`profiles/local.example.yaml`). Only the keys in ALLOWED are accepted; `~` is expanded; a
value with whitespace or make/shell metacharacters is refused, so the output is safe to `eval`
in make. Prints one line of space-separated `KEY=value` tokens; exits 2 with a message on any
problem (the Makefile then stops). Standard library only, Python 3.9+.

    python3 system/agent/scripts/profile_env.py profiles/local.yaml
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ALLOWED = ("MACHINE", "REAL_DATA_ROOT", "DATA_DIR", "LLM_PROVIDER", "NIGHTLY_CONFIG")
MACHINES = ("laptop", "local", "silver")
LINE = re.compile(r"^([A-Z][A-Z0-9_]*):\s*(.*?)\s*$")
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_./~@+,:=-]+$")


class ProfileError(ValueError):
    pass


def _value(raw: str) -> str:
    value = raw.split(" #", 1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def parse(text: str) -> dict[str, str]:
    """`KEY: value` lines; blank lines and `#` comments are skipped; nothing nested."""
    settings: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = LINE.match(line)
        if match is None:
            raise ProfileError(f"line {number}: expected `KEY: value` (flat, upper-case keys)")
        key, value = match.group(1), _value(match.group(2))
        if key not in ALLOWED:
            raise ProfileError(f"line {number}: unknown key {key}; allowed: {', '.join(ALLOWED)}")
        if not SAFE_VALUE.match(value):
            raise ProfileError(f"line {number}: {key} has spaces or special characters")
        settings[key] = os.path.expanduser(value) if value.startswith("~") else value
    if settings.get("MACHINE", "laptop") not in MACHINES:
        raise ProfileError(f"MACHINE must be one of {', '.join(MACHINES)}")
    return settings


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: profile_env.py profiles/<name>.yaml", file=sys.stderr)
        return 2
    try:
        settings = parse(Path(argv[0]).read_text("utf-8"))
    except (OSError, ProfileError) as exc:
        print(f"profile {argv[0]}: {exc}", file=sys.stderr)
        return 2
    print(" ".join(f"{key}={value}" for key, value in settings.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
