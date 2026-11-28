"""Pure, deterministic conversion of the values Haiku copies as text.

Every parser returns the value (or None) and a flag:
- `ok`: converted;
- `missing`: no text;
- `ambiguous`: readable more than one way (e.g. "1.234", or two dates);
- `unparsed`: not a value of that kind.
`read.py` adds three more: `from_number` (the model sent a JSON number, not text),
`missing_but_in_evidence` (no date, but the line's evidence shows one) and `not_in_pdf` (the text
is not written anywhere in the PDF's text layer). `consensus.py` adds `readings_disagree` (two
readings of the same PDF give different values).
"""

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal, NamedTuple

from steps.shared.dates import NUMERIC, explicit_dates

Flag = Literal[
    "ok",
    "missing",
    "ambiguous",
    "unparsed",
    "from_number",
    "missing_but_in_evidence",
    "not_in_pdf",
    "readings_disagree",
]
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
# "9.146", "12.345", "1.234.567": groups of three digits after a dot are one whole number
_THOUSANDS = re.compile(r"(?<![\w.,])\d{1,3}(?:\.\d{3})+(?![\w,]|\.\d)")

# Innova item codes: N + 6 digits + 1 letter (the base), optional 3-digit suffix, optional 4 digits
# before the N; any case. A drawing / revision number after the code ("-02", "_05") is not part
# of it.
_BASE = r"N\d{6}[A-Z]"
INNOVA_ITEM = re.compile(rf"(?:\d{{4}})?{_BASE}(?:\d{{3}})?", re.IGNORECASE)
_INNOVA_DRAWING = re.compile(
    rf"((?:\d{{4}})?{_BASE}(?:\d{{3}})?)\s*[-_]\s*\d{{1,3}}", re.IGNORECASE
)
_INNOVA_IN_TEXT = re.compile(
    rf"(?<![A-Za-z0-9])(?:\d{{4}})?({_BASE})(\d{{3}})?(?![A-Za-z0-9])", re.IGNORECASE
)
ItemCodeFix = Literal["drawing_suffix_stripped"]

UNIT_ALIASES = {"PZ": "NR", "PCS": "NR", "NR": "NR", "N.": "NR", "PEZZI": "NR"}
# thousands of pieces: the quantity is multiplied by 1000, the unit becomes NR
THOUSAND_UNITS = frozenset({"TH", "MIGL", "1000"})
THOUSAND = Decimal(1000)

# date_label (lower case) -> kind; a label matching both kinds, or none, says nothing
DATE_LABEL_WORDS: dict[DateKind, tuple[str, ...]] = {
    "ship": (
        "evas",
        "sped",
        "dispatch",
        "ship",
        "versand",
        "partenza",
        "ritiro",
        "pick up",
        "pickup",
        "pick-up",
    ),
    "delivery": ("cons", "deliver", "arriv", "liefer", "resa"),
}


# Labels written next to a header reference. The customer's (Innova's) order: kept; the
# supplier's own numbers: dropped. Labels and entries are compared normalized (`_norm_label`:
# lower case, one kind of apostrophe, punctuation as spaces), so "N.d’ord.cliente" equals
# "n d'ord cliente". Entries match at the start of a word and may continue ("vs rif" ->
# "Vs. riferimento"); entries of two letters or fewer ("po") must be a whole word.
# Customer entries are checked first: what they match is taken out of the label before the
# supplier entries are checked ("Nr. Documento Esterno" is customer although "documento" is a
# supplier entry). A label with both "ord" and "cliente" is the customer's.
CUSTOMER_REF_LABELS = (
    "vs rif",
    "vostro rif",
    "vs ordine",
    "vs ord",
    "vostro ordine",
    "riferimenti",
    "rif ordine",
    "your order",
    "your ref",
    "your p order",
    "customer order",
    "order no",
    "ordine fornitore",  # written by the supplier: Innova's order to them
    "documento esterno",
    "po",
)
SUPPLIER_REF_LABELS = (
    "offerta",
    "offer",
    "preventivo",
    "nostro",
    "ns",
    "our ref",
    "documento",
    "codice cliente",
    "cod cliente",
    "nr cliente",
    "customer code",
    "customer no",
    "n d'ord",
    "conferma",
    "confirmation",
    "intestatario",
    "destinazione",
)
# A standing / blanket order is not the order being confirmed: dropped like a supplier number.
# Checked before everything else ("rif ordine aperto" would otherwise match "rif ordine").
DISCARD_REF_LABELS = (
    "ordine aperto",
    "open order",
    "blanket order",
    "ordine quadro",
    "contratto quadro",
)
RefLabelKind = Literal["customer", "supplier", "discard"]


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
    ("AB12345") is not a reference. Groups of three digits after a dot are one number
    ("9.146" -> 9146). Not checked against the ERP here."""
    if text is None:
        return None
    without_dates = NUMERIC.sub(" ", text)
    without_dates = _THOUSANDS.sub(lambda m: m.group(0).replace(".", ""), without_dates)
    dates = {d for m in NUMERIC.finditer(text) for d in explicit_dates(m.group(0), date.min)}
    when = next(iter(dates)) if len(dates) == 1 else None
    if match := _REF_YEAR_FIRST.search(without_dates):
        return OrderRefParts(match.group(2), "", when, int(match.group(1)))
    if match := _REF_YEAR_LAST.search(without_dates):
        return OrderRefParts(match.group(1), "", when, int(match.group(2)))
    if match := _REF_SERIES.search(without_dates):
        return OrderRefParts(match.group(1), (match.group(2) or "").upper(), when, None)
    return None


_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})
_LABEL_PUNCT = re.compile(r"[^\w'/]+")


def _norm_label(text: str) -> str:
    return " ".join(_LABEL_PUNCT.sub(" ", text.lower().translate(_APOSTROPHES)).split())


def _label_pattern(entry: str) -> re.Pattern[str]:
    entry = _norm_label(entry)
    end = r"(?![a-z0-9])" if len(entry) <= 2 else ""
    return re.compile(rf"(?<![a-z0-9]){re.escape(entry)}{end}")


_CUSTOMER_PATTERNS = tuple(_label_pattern(e) for e in CUSTOMER_REF_LABELS)
_SUPPLIER_PATTERNS = tuple(_label_pattern(e) for e in SUPPLIER_REF_LABELS)
_DISCARD_PATTERNS = tuple(_label_pattern(e) for e in DISCARD_REF_LABELS)
_ORD, _CLIENTE = _label_pattern("ord"), _label_pattern("cliente")


def ref_label_kind(label: str | None) -> RefLabelKind | None:
    """discard for a standing / blanket order; else customer / supplier when the label names
    exactly one of the two; else None. Customer entries first, then the supplier entries on what
    they left (see the tables)."""
    if not label or not label.strip():
        return None
    low = _norm_label(label)
    if any(p.search(low) for p in _DISCARD_PATTERNS):
        return "discard"
    if _ORD.search(low) and _CLIENTE.search(low):
        return "customer"
    rest, customer = low, False
    for pattern in _CUSTOMER_PATTERNS:
        if pattern.search(rest):
            customer, rest = True, pattern.sub(" ", rest)
    supplier = any(p.search(rest) for p in _SUPPLIER_PATTERNS)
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


def _unit_key(text: str) -> str:
    return text.strip().upper().rstrip(".") or text.strip().upper()


def normalize_unit(text: str | None) -> str | None:
    """Upper case and trimmed; piece aliases and thousands (TH, MIGL, 1000) become NR;
    empty -> None. A thousands unit also needs the quantity converted (`is_thousand_unit`)."""
    if text is None or not text.strip():
        return None
    unit = text.strip().upper()
    if _unit_key(unit) in THOUSAND_UNITS:
        return "NR"
    return UNIT_ALIASES.get(unit, unit)


def is_thousand_unit(text: str | None) -> bool:
    """TH, MIGL or 1000 (any case, a trailing dot allowed): the quantity counts thousands."""
    return bool(text) and _unit_key(str(text)) in THOUSAND_UNITS


def innova_code(text: str | None) -> tuple[str | None, ItemCodeFix | None]:
    """The Innova item code a field holds, upper case: "n123456a" -> N123456A. A drawing or
    revision number after it ("N123456B-02", "N123456H_05") is dropped and flagged
    `drawing_suffix_stripped`. Anything else -> (None, None)."""
    if not text or not text.strip():
        return None, None
    s = text.strip()
    if INNOVA_ITEM.fullmatch(s):
        return s.upper(), None
    if match := _INNOVA_DRAWING.fullmatch(s):
        return match.group(1).upper(), "drawing_suffix_stripped"
    return None, None


def is_innova_item(text: str | None) -> bool:
    """N + 6 digits + 1 letter, optional 3-digit suffix, optional 4 digits before the N; any
    case. With a drawing suffix ("-02") it is not a clean code: see `innova_code`."""
    return bool(text) and INNOVA_ITEM.fullmatch(str(text).strip()) is not None


def innova_base(code: str) -> str | None:
    """The N + 6 digits + letter part of a code (no prefix, no suffix), upper case."""
    match = _INNOVA_IN_TEXT.search(code)
    return match.group(1).upper() if match else None


def innova_codes_in(text: str | None) -> list[str]:
    """Every Innova code written in a text, upper case, in order, each once ("N123456B-02"
    gives N123456B: the drawing number is not part of it)."""
    if not text:
        return []
    found = (m.group(0).upper() for m in _INNOVA_IN_TEXT.finditer(text))
    return list(dict.fromkeys(found))


def innova_bases_in(text: str | None) -> set[str]:
    """The base of every Innova code written in a text (for the missing-lines check)."""
    if not text:
        return set()
    return {m.group(1).upper() for m in _INNOVA_IN_TEXT.finditer(text)}


def codes_with_base(text: str | None, base: str) -> list[str]:
    """The codes written in a text that start with `base` (base or base + 3 digits, no 4-digit
    prefix), upper case, longest first."""
    if not text:
        return []
    found = {
        m.group(1).upper() + (m.group(2) or "")
        for m in _INNOVA_IN_TEXT.finditer(text)
        if m.group(1).upper() == base
    }
    return sorted(found, key=lambda c: (-len(c), c))


def full_code_in(text: str | None, base: str | None = None) -> str | None:
    """The one complete Innova code of a text: with `base`, the one code of that base that has
    the 3-digit suffix; without, the one code written. None when there is none or more than one."""
    codes = innova_codes_in(text)
    if base is not None:
        codes = [c for c in codes if innova_base(c) == base and not c.endswith(base)]
    return codes[0] if len(codes) == 1 else None


def date_kind_from_label(label: str | None) -> DateKind | None:
    """The kind the label names, when it names exactly one; else None (the model's kind is used)."""
    if not label:
        return None
    low = label.lower()
    kinds = [k for k, words in DATE_LABEL_WORDS.items() if any(w in low for w in words)]
    return kinds[0] if len(kinds) == 1 else None
