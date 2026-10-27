"""Rule thresholds from a JSON config file (config, not code). See config/rules.json."""

import json
from dataclasses import fields, replace
from datetime import date
from pathlib import Path

from innova_agent.readmodel.config import RulesConfig

DEFAULT_RULES_FILE = Path(__file__).resolve().parents[3] / "config" / "rules.json"
_NUMERIC = {
    f.name: f.type
    for f in fields(RulesConfig)
    if f.name not in ("do_not_chase", "supplier_closures")
}


class RulesFileError(ValueError):
    """The rules file has an unknown key or an invalid value."""


def _number(key: str, value: object) -> int | float:
    expected = float if _NUMERIC[key] in (float, "float") else int
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RulesFileError(f"{key} must be a number")
    if expected is int and not isinstance(value, int):
        raise RulesFileError(f"{key} must be a whole number")
    if value < 0:
        raise RulesFileError(f"{key} must not be negative")
    return expected(value)


def load_rules(path: Path | None, *, do_not_chase: frozenset[str]) -> RulesConfig:
    """Defaults, overridden by the file (if any); do-not-chase = file list ∪ `do_not_chase`."""
    cfg = RulesConfig(do_not_chase=do_not_chase)
    if path is None or not path.is_file():
        return cfg
    payload = json.loads(path.read_text("utf-8"))
    if not isinstance(payload, dict):
        raise RulesFileError("rules file must be a JSON object")
    changes: dict[str, object] = {}
    for key, value in payload.items():
        if key == "do_not_chase":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise RulesFileError("do_not_chase must be a list of account strings")
            changes["do_not_chase"] = do_not_chase | frozenset(value)
        elif key == "supplier_closures":
            if not isinstance(value, dict):
                raise RulesFileError("supplier_closures must map account -> [dates]")
            try:
                changes["supplier_closures"] = {
                    str(acc): frozenset(date.fromisoformat(d) for d in days)
                    for acc, days in value.items()
                }
            except (TypeError, ValueError) as exc:
                raise RulesFileError(f"supplier_closures: {exc}") from exc
        elif key in _NUMERIC:
            changes[key] = _number(key, value)
        elif key.startswith("_"):
            continue  # comments
        else:
            raise RulesFileError(f"unknown rule {key!r}")
    return replace(cfg, **changes)  # type: ignore[arg-type]
