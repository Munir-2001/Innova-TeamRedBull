"""Is a value the model returned written in the PDF's own text layer? Pure and deterministic.

`PdfIndex` is built once per reading from the raw text layer. Each check answers with a level:
- `exact`: the value is written as a whole token (a number is never found inside a longer one);
- `normalized`: the same number or date is written another way ("1.250,00" = "1250" =
  "1,250.00"; "18/11/2025" = "2025-11-18");
- `ungrounded`: not written. The reader then does not use the value (`read.check_values`).

Full dates are taken out of the text before its numbers are listed, so a day, month or year is
never "the quantity". A decimal number glued to the digits of the column before it
("16/07/247,60000") is still found: `normalized`.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from steps.shared.dates import ISO, NUMERIC, explicit_dates

Grounding = Literal["exact", "normalized", "ungrounded"]

_SPACE = re.compile(r"\s+")
_NUMBER_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
_DIGITS = re.compile(r"\d+")
_DECORATION = re.compile(r"(?i)€|eur|usd|\$|%")
_DIGIT_SPACE = re.compile(r"(?<=\d)\s+(?=\d)")


def squash(text: str) -> str:
    """Compared without spaces and case."""
    return _SPACE.sub("", text).casefold()


def _readings(token: str) -> set[Decimal]:
    """Every number a written token can mean: "," or "." as the decimal mark, the other one as
    the thousands mark (only in groups of three digits, before the decimal mark)."""
    out: set[Decimal] = set()
    for decimal_mark, thousands_mark in ((",", "."), (".", ",")):
        whole, mark, decimals = token.partition(decimal_mark)
        if decimal_mark in decimals or thousands_mark in decimals or (mark and not decimals):
            continue
        groups = whole.split(thousands_mark)
        if not all(g.isdigit() for g in groups) or any(len(g) != 3 for g in groups[1:]):
            continue
        if len(groups) > 1 and not 1 <= len(groups[0]) <= 3:
            continue
        if decimals and not decimals.isdigit():
            continue
        out.add(Decimal("".join(groups) + ("." + decimals if decimals else "")))
    return out


def _full_dates(written: str) -> set[date]:
    return explicit_dates(written, date.min)


class PdfIndex:
    """What the text layer of the PDFs of one reading holds, in the forms the checks need."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.squashed = squash(text)
        self.dates: set[date] = set()
        spans: list[tuple[int, int]] = []
        for pattern in (NUMERIC, ISO):
            for match in pattern.finditer(text):
                found = {d for d in _full_dates(match.group(0)) if 2000 <= d.year <= 2099}
                if found:  # a calendar date written with its year (2 or 4 digits)
                    self.dates |= found
                    spans.append(match.span())
        without_dates = list(text)
        for start, end in spans:
            without_dates[start:end] = " " * (end - start)
        self._numbers_text = "".join(without_dates)
        self.number_tokens: set[str] = set()
        self.numbers: set[Decimal] = set()
        for match in _NUMBER_TOKEN.finditer(self._numbers_text):
            token = match.group(0)
            self.number_tokens.add(token)
            self.numbers |= _readings(token)
        # digit runs of the whole text (dates included): order and document numbers
        self.digit_runs: set[str] = {m.group(0).lstrip("0") or "0" for m in _DIGITS.finditer(text)}
        self.digit_runs |= {  # "9.146" is 9146
            t.replace(".", "").lstrip("0") for t in self.number_tokens if "." in t and "," not in t
        }

    # ---- values --------------------------------------------------------------------------------
    def number(self, text: str | None) -> Grounding:
        """A quantity, price, discount or amount, as the model wrote it."""
        if text is None or not text.strip():
            return "exact"  # nothing returned: nothing to ground
        cleaned = _DIGIT_SPACE.sub("", _DECORATION.sub("", text)).strip().lstrip("+-").strip()
        if cleaned in self.number_tokens:
            return "exact"
        values = _readings(cleaned)
        if not values:
            # not a plain number ("10 PZ", "5+5"): its text must be written as it is
            return "exact" if self.has_token(cleaned) else "ungrounded"
        if values & self.numbers:
            return "normalized"
        if any(self._glued_decimal(v) for v in values):
            return "normalized"
        # thousands written with a space ("1 250,00") are two tokens of the text: the value
        # counts when it is written with its space, as a whole
        spaced = _DECORATION.sub("", text).strip().lstrip("+-").strip()
        if _DIGIT_SPACE.search(spaced) and self.has_token(spaced):
            return "exact"
        return "ungrounded"

    def _glued_decimal(self, value: Decimal) -> bool:
        """A number with decimals whose integer part ends a longer digit run."""
        whole, _, decimals = f"{abs(value):f}".partition(".")
        decimals = decimals.rstrip("0")
        if not decimals:
            return False
        pattern = re.compile(rf"(?<![.,]){re.escape(whole)}[.,]{decimals}0*(?!\d)")
        return pattern.search(self._numbers_text) is not None

    def date(self, text: str | None, value: date | None) -> Grounding:
        """A date: its text written as a token, or the same day written in full another way."""
        if text is None or not text.strip():
            return "exact"
        if self.has_token(text):
            return "exact"
        if value is not None and value in self.dates:
            return "normalized"
        return "ungrounded"

    def code(self, text: str | None) -> Grounding:
        """An item code or a document number: written as a whole token (spaces and case apart)."""
        if text is None or not text.strip():
            return "exact"
        return "exact" if self.has_token(text) else "ungrounded"

    def order_number(self, number: str | None) -> Grounding:
        """The digits of an order reference: a whole run of digits of the text."""
        if not number:
            return "exact"
        return "exact" if (number.lstrip("0") or "0") in self.digit_runs else "ungrounded"

    def has_token(self, value: str) -> bool:
        """`value` is written in the text (spaces and case apart) and not inside a longer run of
        the same kind: its first and last characters do not continue a number or a word."""
        chars = [c for c in value if not c.isspace()]
        if not chars:
            return True
        body = r"\s*".join(re.escape(c) for c in chars)
        pattern = re.compile(_edge(chars[0], "<") + body + _edge(chars[-1], "="), re.IGNORECASE)
        return pattern.search(self.text) is not None


def _edge(char: str, look: Literal["<", "="]) -> str:
    """A lookaround that refuses a neighbour of the same kind as `char` (digit or letter)."""
    behind = "<" if look == "<" else ""
    if char.isdigit():
        return rf"(?{behind}!\d)"
    if char.isalpha():
        return rf"(?{behind}![^\W\d_])"
    return ""
