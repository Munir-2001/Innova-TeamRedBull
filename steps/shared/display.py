# Shared · display formats used by the steps' texts and by the app: the PO line display code and
#   the number format of the templates.
# Called by: s09_proposal/draft.py, the assistant, the exports, the API.
"""Display formats. `order_code` is display-only (contract rule): keys are always (a, s, n, r)."""

from typing import Protocol


class PoLineKey(Protocol):
    """A PO line key with string parts (the app's `PoLineRef` is one)."""

    @property
    def a(self) -> str: ...
    @property
    def n(self) -> str: ...
    @property
    def r(self) -> str: ...


def order_code(ref: PoLineKey) -> str:
    """Display code of a PO line: `O` + year + 8-digit number + ` /` + line."""
    n = f"{int(ref.n):08d}" if ref.n.isdigit() else ref.n
    return f"O{ref.a}{n} /{ref.r}"


def fmt_num(value: float) -> str:
    """The template's number format: at most 3 decimals, no trailing zeros (15.0 -> `15`,
    7.5 -> `7.5`, 1.9286 -> `1.929`)."""
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text
