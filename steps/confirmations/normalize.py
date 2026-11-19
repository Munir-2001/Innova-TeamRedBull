"""Pure, deterministic conversion of the values Haiku copies as text.

Every parser returns the value (or None) and a flag:
- `ok`: converted;
- `missing`: no text;
- `ambiguous`: readable more than one way (e.g. "1.234", or two dates);
- `unparsed`: not a value of that kind.
`read.py` adds two more: `from_number` (the model sent a JSON number, not text) and
`missing_but_in_evidence` (no date, but the line's evidence shows one).
"""

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal, NamedTuple

from steps.shared.dates import NUMERIC, explicit_dates

Flag = Literal["ok", "missing", "ambiguous", "unparsed", "from_number", "missing_but_in_evidence"]
Style = Literal["it", "en"]
DateKind = Literal["ship", "delivery", "unknown"]

_NUMBER = re.compile(r"-?\d[\d.,]*")
_DIGIT_SPACE = re.compile(r"(?<=\d)\s+(?=\d)")
_DECORATION = re.compile(r"(?i)€|eur|usd|\$|%")
_YEAR = r"(20\d{2})"
# A number glued to letters before it ("AB12345") is a supplier code, not an order reference
_REF_YEAR_FIRST = re.compile(rf"(?<![\w/]){_YEAR}\s*/\s*(\d{{2,10}})(?![\w/])")
_REF_YEAR_LAST = re.compile(rf"(?<![\w/])(\d{{2,10}})\s*/\s*{_YEAR}(?![\w/])")
_REF_SERIES = re.compile(r"(?<![\w/])(\d{2,10})(?:\s*/\s*([A-Za-z]{1,3}))?(?![\w/])")

INNOVA_ITEM = re.compile(r"^(?:\d{4})?N\d{6}[A-Z](?:\d{3})?$")

UNIT_ALIASES = {"PZ": "NR", "PCS": "NR", "NR": "NR", "N.": "NR", "PEZZI": "NR"}

# date_label (lower case) -> kind; a label matching both kinds, or none, says nothing
DATE_LABEL_WORDS: dict[DateKind, tuple[str, ...]] = {
    "ship": ("evas", "sped", "dispatch", "ship", "versand", "partenza"),
    "delivery": ("cons", "deliver", "arriv", "liefer", "resa"),
}


# Labels written next to a header reference (lower case). The customer's (Innova's) order: kept;
# the supplier's own numbers: dropped. Entries match at the start of a word and may continue
# ("vs. rif" -> "Vs. riferimento"); entries of two letters or fewer ("po") must be a whole word.
CUSTOMER_REF_LABELS = (
    "vs. rif",
    "vs rif",
    "vostro rif",
    "vs. ordine",
    "vs ordine",
    "vostro ordine",
    "riferimenti",
    "rif. ordine",
    "your order",
    "your ref",
    "customer order",
    "order no",
    "po",
)
SUPPLIER_REF_LABELS = (
    "offerta",
    "offer",
    "preventivo",
    "nostro",
    "ns.",
    "our ref",
    "documento",
    "codice cliente",
    "customer code",
)
RefLabelKind = Literal["customer", "supplier"]


class OrderRefParts(NamedTuple):
    number: str
    series: str
    order_date: date | None
    year: int | None


def _clean_number(text: str) -> str:
    return _DIGIT_SPACE.sub("", _DECORATION.sub("", text)).strip()


def _single_separator_style(s: str) -> Style | None:
    """The style a number with one separator shows by itself, if it is not ambiguous."""
    sep = "," if "," in s else "."
    head, tail = s.rsplit(sep, 1)
    if s.count(sep) > 1:  # repeated: thousands
        return "it" if sep == "." else "en"
    if len(tail) != 3 or head.lstrip("-") in ("", "0"):  # 1-2 or 4+ decimals, or "0,500"
        return "it" if sep == "," else "en"
    return None


def parse_number(text: str | None, style: Style | None = None) -> tuple[Decimal | None, Flag]:
    """IT and EN numbers. With both separators the last is the decimal one. One separator before
    exactly three digits ("1.234") is ambiguous unless `style` (the document's) settles it."""
    if text is None or not text.strip():
        return None, "missing"
    s = _clean_number(text)
    if not _NUMBER.fullmatch(s):
        return None, "unparsed"
    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        decimal_sep = "," if s.rfind(",") > s.rfind(".") else "."
    elif has_dot or has_comma:
        own = _single_separator_style(s)
        resolved = own or style
        if resolved is None:
            return None, "ambiguous"
        decimal_sep = "," if resolved == "it" else "."
    else:
        decimal_sep = "."
    thousands = "." if decimal_sep == "," else ","
    plain = s.replace(thousands, "")
    if plain.count(decimal_sep) > 1:
        return None, "unparsed"
    try:
        return Decimal(plain.replace(decimal_sep, ".")), "ok"
    except InvalidOperation:
        return None, "unparsed"


def number_style(texts: Iterable[str | None]) -> Style | None:
    """The document's number style from its unambiguous numbers; None when they disagree."""
    seen: set[Style] = set()
    for text in texts:
        if not text:
            continue
        s = _clean_number(text)
        if not _NUMBER.fullmatch(s):
            continue
        if "." in s and "," in s:
            seen.add("it" if s.rfind(",") > s.rfind(".") else "en")
        elif "." in s or "," in s:
            own = _single_separator_style(s)
            if own:
                seen.add(own)
    return seen.pop() if len(seen) == 1 else None


def parse_date(text: str | None, email_date: date) -> tuple[date | None, Flag]:
    """Exactly one date written in `text` (shared recogniser); none = unparsed, more = ambiguous."""
    if text is None or not text.strip():
        return None, "missing"
    found = explicit_dates(text, email_date)
    if len(found) == 1:
        return next(iter(found)), "ok"
    return None, "unparsed" if not found else "ambiguous"


def parse_order_ref(text: str | None) -> OrderRefParts | None:
    """Number, series, date and year as written:
    "473/C from 27.10.2025" -> 473, C, 2025-10-27; "O 2025/8036" or "8036/2025" -> 8036, year 2025.
    Next to "/", four digits from 2000 to 2099 are the year, 1-3 letters the series. The date is
    kept only when exactly one full date is written. A number with letters glued before it
    ("AB12345") is not a reference. Not checked against the ERP here."""
    if text is None:
        return None
    without_dates = NUMERIC.sub(" ", text)
    dates = {d for m in NUMERIC.finditer(text) for d in explicit_dates(m.group(0), date.min)}
    when = next(iter(dates)) if len(dates) == 1 else None
    if match := _REF_YEAR_FIRST.search(without_dates):
        return OrderRefParts(match.group(2), "", when, int(match.group(1)))
    if match := _REF_YEAR_LAST.search(without_dates):
        return OrderRefParts(match.group(1), "", when, int(match.group(2)))
    if match := _REF_SERIES.search(without_dates):
        return OrderRefParts(match.group(1), (match.group(2) or "").upper(), when, None)
    return None


def _label_has(label: str, entry: str) -> bool:
    end = r"(?![a-z0-9])" if len(entry) <= 2 else ""
    return re.search(rf"(?<![a-z0-9]){re.escape(entry)}{end}", label) is not None


def ref_label_kind(label: str | None) -> RefLabelKind | None:
    """customer / supplier when the label names exactly one of the two; else None."""
    if not label or not label.strip():
        return None
    low = " ".join(label.lower().split())
    customer = any(_label_has(low, e) for e in CUSTOMER_REF_LABELS)
    supplier = any(_label_has(low, e) for e in SUPPLIER_REF_LABELS)
    if customer == supplier:
        return None
    return "customer" if customer else "supplier"


_CURRENCY = re.compile(r"(?:[^\W\d_]|[€$£]){1,5}")


def clean_currency(text: str | None) -> str | None:
    """The currency as written ("EUR", "€", "CHF") when it is at most 5 letters or €, $, £;
    anything else (a comment, a sentence) -> None."""
    if text is None:
        return None
    s = text.strip()
    return s if _CURRENCY.fullmatch(s) else None


def normalize_unit(text: str | None) -> str | None:
    """Upper case and trimmed; piece aliases become NR; empty -> None."""
    if text is None or not text.strip():
        return None
    unit = text.strip().upper()
    return UNIT_ALIASES.get(unit, unit)


def is_innova_item(text: str | None) -> bool:
    """N + 6 digits + 1 letter, optional 3-digit suffix, optional 4 digits before the N."""
    return bool(text) and bool(INNOVA_ITEM.match(str(text).strip().upper()))


def date_kind_from_label(label: str | None) -> DateKind | None:
    """The kind the label names, when it names exactly one; else None (the model's kind is used)."""
    if not label:
        return None
    low = label.lower()
    kinds = [k for k, words in DATE_LABEL_WORDS.items() if any(w in low for w in words)]
    return kinds[0] if len(kinds) == 1 else None
