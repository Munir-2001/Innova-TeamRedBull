"""Pure scoring helpers: confusion, Wilson interval, Cohen's kappa, field normalisation."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

WILSON_Z = 1.959964
QTY_TOLERANCE = 1e-6
DELAY_EVENT_TYPES = frozenset({"delay_notice", "new_delivery_date", "partial_delivery"})
UNSURE = "?"

_EXCEL_EPOCH = date(1899, 12, 30)
_EXCEL_SERIAL_MIN = 20_000  # 1954-10-04
_EXCEL_SERIAL_MAX = 80_000  # 2119-01-10
_DATE_FORMATS = ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%Y/%m/%d", "%Y%m%d")
_LIST_SPLIT = re.compile(r"[;,|\s]+")
_LIST_SPLIT_KEEP_SPACES = re.compile(r"[;,|\n]+")
_LEADING_ZEROS = re.compile(r"(?<!\d)0+(?=\d)")
_NUMBER_TOKEN = re.compile(r"[-+]?\d+(?:[.,]\d+)*")
_QTY_KEYS = ("qty", "quantity", "quantita", "quantità", "qta")


@dataclass(frozen=True)
class Confusion:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def n(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def precision(self) -> float | None:
        return ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return ratio(self.tp, self.tp + self.fn)

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or p + r == 0:
            return None
        return 2 * p * r / (p + r)


def ratio(k: int, n: int) -> float | None:
    return None if n == 0 else k / n


def confusion(pairs: Iterable[tuple[bool, bool]]) -> Confusion:
    """`pairs` = (predicted positive, truly positive)."""
    counts = Counter(pairs)
    return Confusion(
        tp=counts[(True, True)],
        fp=counts[(True, False)],
        fn=counts[(False, True)],
        tn=counts[(False, False)],
    )


def wilson(k: int, n: int, z: float = WILSON_Z) -> tuple[float, float] | None:
    """95 % Wilson score interval for k successes out of n; None when n = 0."""
    if n == 0:
        return None
    p = k / n
    z2 = z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Cohen's kappa for two raters; None when n = 0 or chance agreement is 1."""
    n = len(pairs)
    if n == 0:
        return None
    observed = sum(1 for a, b in pairs if a == b) / n
    first = Counter(a for a, _ in pairs)
    second = Counter(b for _, b in pairs)
    expected = sum(first[c] * second[c] for c in first) / (n * n)
    if expected >= 1:
        return None
    return (observed - expected) / (1 - expected)


def is_blank_or_unsure(value: str) -> bool:
    return value.strip() in ("", UNSURE)


def is_delay_prediction(event_type: str) -> bool:
    return event_type.strip().lower() in DELAY_EVENT_TYPES


def yes_no(value: str) -> bool | None:
    v = value.strip().upper()
    return True if v in ("Y", "YES") else False if v in ("N", "NO") else None


def split_list(text: str) -> list[str]:
    """A list held in text: JSON list, or values split on `;`, `,`, `|` or whitespace."""
    t = text.strip()
    if not t:
        return []
    if t.startswith("["):
        try:
            parsed = json.loads(t)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    return [s for s in _LIST_SPLIT.split(t) if s]


def list_candidates(text: str) -> list[str]:
    """`split_list` plus a split that keeps spaces inside a value (`PO 900`)."""
    kept = [s.strip() for s in _LIST_SPLIT_KEEP_SPACES.split(text.strip().strip("[]")) if s.strip()]
    return split_list(text) + kept


def norm_order(value: str) -> str:
    """Upper case, no spaces or quotes, no leading zeros in any digit run."""
    compact = re.sub(r"[\s\"']", "", value.upper())
    return _LEADING_ZEROS.sub("", compact)


def norm_item(value: str) -> str:
    return value.strip().strip("\"'").upper()


def parse_date(value: str) -> date | None:
    """ISO (optionally with a time), dd/mm/yyyy, dd.mm.yyyy, yyyymmdd or an Excel serial."""
    t = value.strip()
    if not t:
        return None
    iso = re.match(r"^(\d{4}-\d{2}-\d{2})", t)
    if iso:
        try:
            return date.fromisoformat(iso.group(1))
        except ValueError:
            return None
    if re.fullmatch(r"\d{5}(\.\d+)?", t):
        serial = float(t)
        if _EXCEL_SERIAL_MIN <= serial <= _EXCEL_SERIAL_MAX:
            return _EXCEL_EPOCH + timedelta(days=int(serial))
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def parse_number(value: str) -> float | None:
    """`1.234,5`, `1,234.5`, `12,5`, `1234.5`. A single comma is a decimal comma."""
    t = re.sub(r"[\s ']", "", value)
    if not re.fullmatch(r"[-+]?[\d.,]*\d[\d.,]*", t):
        return None
    if "," in t and "." in t:
        decimal = "," if t.rfind(",") > t.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        t = t.replace(thousands, "").replace(decimal, ".")
    elif t.count(",") > 1 or t.count(".") > 1:
        t = t.replace(",", "").replace(".", "")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _is_qty_key(key: str) -> bool:
    k = key.lower()
    return any(q in k for q in _QTY_KEYS)


def _walk_json(node: object, under_qty: bool, qty: list[float], other: list[float]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _walk_json(v, _is_qty_key(str(k)), qty, other)
    elif isinstance(node, list):
        for v in node:
            _walk_json(v, under_qty, qty, other)
    elif isinstance(node, bool) or node is None:
        return
    else:
        num = float(node) if isinstance(node, int | float) else parse_number(str(node))
        if num is not None:
            (qty if under_qty else other).append(num)


def extract_quantities(text: str) -> list[float]:
    """JSON: values under qty-like keys (else every number); plain text: every number."""
    t = text.strip()
    if t[:1] in ("[", "{"):
        try:
            parsed = json.loads(t)
        except json.JSONDecodeError:
            parsed = None
        if parsed is not None:
            qty: list[float] = []
            other: list[float] = []
            _walk_json(parsed, False, qty, other)
            return qty or other
    numbers = (parse_number(tok) for tok in _NUMBER_TOKEN.findall(t))
    return [n for n in numbers if n is not None]


# --- LLM value vs human value; None = the human value cannot be read -----------------


def event_type_correct(llm: str, human: str) -> bool | None:
    return llm.strip().lower() == human.strip().lower()


def order_correct(llm: str, human: str) -> bool | None:
    target = norm_order(human)
    return bool(target) and target in {norm_order(c) for c in list_candidates(llm)}


def item_correct(llm: str, human: str) -> bool | None:
    target = norm_item(human)
    return bool(target) and target in {norm_item(c) for c in list_candidates(llm)}


def date_correct(llm: str, human: str) -> bool | None:
    truth = parse_date(human)
    if truth is None:
        return None
    return parse_date(llm) == truth


def quantity_correct(llm: str, human: str) -> bool | None:
    truth = parse_number(human)
    if truth is None:
        return None
    return any(abs(q - truth) <= QTY_TOLERANCE for q in extract_quantities(llm))


# --- human vs human (agreement on the overlap) ---------------------------------------


def human_equal(column: str, a: str, b: str) -> bool:
    if column == "H_order_number":
        return norm_order(a) == norm_order(b)
    if column == "H_item":
        return norm_item(a) == norm_item(b)
    if column == "H_new_date":
        da, db = parse_date(a), parse_date(b)
        return da == db if da is not None and db is not None else a.strip() == b.strip()
    if column == "H_quantity":
        qa, qb = parse_number(a), parse_number(b)
        if qa is not None and qb is not None:
            return abs(qa - qb) <= QTY_TOLERANCE
        return a.strip() == b.strip()
    return a.strip().lower() == b.strip().lower()
