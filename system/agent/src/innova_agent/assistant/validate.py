"""The numbers check of an assistant answer (docs/reference/agent-plan.md §4 flow 3): every
number-bearing token of the text must come from a tool output. The templates pass by construction;
the LLM loop will run the same check and fall back to the template when it fails.

A token is a run of word characters, `/`, `.`, `-` holding a digit (the idea of `drafting._TOKEN`).
Dates are normalised to ISO (`10/07/2025`, `10 Jul 2025`, `10 luglio 2025` -> `2025-07-10`), so a
date written in any of these forms matches the tool's ISO date. Allowed values are collected
recursively from the outputs' `model_dump()`: numbers in the template format (`text.fmt_num`),
dates as ISO, and the tokens of every string (codes, accounts, the engine's reason and trace
lines); plus the small integers 0-10 (list counts) and any extra counts the caller adds (the
"N more" of a list). A token like `2025/5361/1` passes when each `/` part is allowed.
"""

import re
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from innova_agent.assistant.text import MONTHS, normalise
from steps.shared.display import fmt_num

SMALL_INTS = frozenset(str(i) for i in range(11))

_TOKEN = re.compile(r"[\w/.·-]*\d[\w/.·-]*")
_EDGE = ".,:;)(/·-"
_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_DATE_WITH_MONTH = re.compile(r"\b(\d{1,2})\s+([A-Za-zÀ-ÿ]+)\.?\s+(\d{4})\b")


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _months_to_iso(text: str) -> str:
    """`10 Jul 2025` / `10 luglio 2025` -> `2025-07-10` (other text unchanged)."""

    def swap(m: re.Match[str]) -> str:
        month = MONTHS.get(normalise(m[2]))
        iso = _iso(int(m[3]), month, int(m[1])) if month else None
        return iso or m[0]

    return _DATE_WITH_MONTH.sub(swap, text)


def _clean(token: str) -> str:
    """Trailing punctuation off; a leading `-` kept (a negative number), other leading marks off;
    `10/07/2025` -> ISO."""
    token = token.rstrip(_EDGE)
    sign = "-" if token.startswith("-") and token[1:2].isdigit() else ""
    token = sign + token.lstrip(_EDGE)
    if m := _DMY.match(token):
        return _iso(int(m[3]), int(m[2]), int(m[1])) or token
    return token


def numbers_in(text: str) -> list[str]:
    """The number-bearing tokens of `text`, cleaned, dates as ISO, in order."""
    return [t for t in (_clean(raw) for raw in _TOKEN.findall(_months_to_iso(text))) if t]


def _collect(value: Any, out: set[str]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int | float):
        out.add(fmt_num(value))
    elif isinstance(value, datetime):
        out.add(value.date().isoformat())
    elif isinstance(value, date):
        out.add(value.isoformat())
    elif isinstance(value, str):
        out.update(numbers_in(value))
    elif isinstance(value, dict):
        for inner in value.values():
            _collect(inner, out)
    elif isinstance(value, list | tuple | set | frozenset):
        for inner in value:
            _collect(inner, out)


def allowed_numbers(
    outputs: Iterable[BaseModel | dict[str, Any]], extra: Iterable[int] = ()
) -> frozenset[str]:
    """Every number, date and digit-bearing string token of the outputs, plus 0-10 and `extra`."""
    found: set[str] = set(SMALL_INTS) | {str(n) for n in extra}
    for output in outputs:
        _collect(output.model_dump() if isinstance(output, BaseModel) else output, found)
    return frozenset(found)


def _ok(token: str, allowed: frozenset[str]) -> bool:
    if token in allowed:
        return True
    parts = token.split("/")
    return len(parts) > 1 and all(p and p in allowed for p in parts)


def unknown_numbers(
    text: str, outputs: Iterable[BaseModel | dict[str, Any]], extra: Iterable[int] = ()
) -> list[str]:
    """The tokens of `text` that no tool output holds (empty = the text passes)."""
    allowed = allowed_numbers(outputs, extra)
    return [t for t in numbers_in(text) if not _ok(t, allowed)]


def check(
    text: str, outputs: Iterable[BaseModel | dict[str, Any]], extra: Iterable[int] = ()
) -> bool:
    """True when every number-bearing token of `text` comes from `outputs` (see the module doc)."""
    return not unknown_numbers(text, outputs, extra)
