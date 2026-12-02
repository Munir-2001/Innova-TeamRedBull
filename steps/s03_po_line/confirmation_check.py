# Step 3 · PO line: checks a supplier's order confirmation against the purchase order, line by
#   line: quantity, net price and delivery date.
# Input -> output: confirmation lines (read from the PDF, + the email's updates) + the PO's lines ->
#   checks, mismatches, notes and totals.
# Called by: nothing yet (issue #53: the Confirmations list will call it).
"""The order-confirmation check, ported from the teammate's prototype (`backend/app/compare.py`,
`iadic/Order-Confirmations-Figma-Prototype`).

The LLM only extracts what the PDF and the email say; whether something matches is decided
here, in plain code, so the same input always gives the same verdict. Rules:
- lines are matched by item code (the Innova code first, then the supplier's code, then a PO
  item code written as one part of a code field, e.g. "123456789 / <PO item>"), then by
  quantity; one PO line confirmed as several deliveries is one pair and its quantities are summed;
  several PO lines of one item confirmed as ONE line are one pair too: compared with their sum,
  the earliest requested date, and a price only when every line has the same one;
- quantity must be equal; the unit price is compared net of discount, within
  `price_tolerance`; a LOWER confirmed price is a note (probably an error in Innova's PO), not a
  mismatch;
- the delivery date is compared with the ORIGINAL requested date `d_original` (the stable date
  of the PO line, never the current due date); later is a mismatch, earlier a note; late by
  up to `date_tolerance_days` (default 0: off, Innova sets it) is a note, not a mismatch;
  late only because of our own assumptions is `unknown`, never a mismatch: a date on or before
  the requested date the confirmation itself quotes when that is later than `d_original`
  (Innova re-dated the order before the supplier confirmed), or, only with ship days set
  (CONFIRMATION_SHIP_DAYS > 0; the app's default 0 compares a ship date as written), a ship
  date on or before the requested date whose estimated arrival (ship + ship days) is later;
- a PO line whose item is a one-letter placeholder ("D": a descriptive, free-text line) has no
  code to compare: the only confirmation line left unmatched is paired with it when no coded
  PO line is left; else it is `unknown` ("not compared"), never a missing line or a wrong item;
- whether a printed price is gross or already net is read from the line amount, never
  assumed (`net_unit_price`); a discount with no line amount, or an amount that fits neither
  reading, is "not checked";
- a blank, zero or hidden quantity or price is "not checked", never a mismatch;
- the verdict is `matched` only when no value differs AND every key value (quantity, unit
  price, delivery date) of every paired line was compared; with no mismatch and a key value
  not compared (blank, hidden, not in the PDF text, an unreadable email update, a net price
  not known, no value on the PO) it is `to_check`; with nothing compared at all `not_checked`.
  A price that neither the PO nor the confirmation states is not a value to compare;
- a confirmation line not on the PO plus a PO line not confirmed, with the same quantity, is one
  `wrong_item` mismatch (most likely the wrong code);
- the same price gap or date slip on several lines is shown once.

`apply_email_updates` puts what the supplier wrote in the email body (a new date for some pieces)
on top of the PDF values before the check. An update whose value cannot be read keeps the PDF
value, and that field of the line is then never reported `ok`: it is `unknown`, or a mismatch
when the PDF value itself differs. Thresholds are in `ConfirmationConfig`.
"""

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

Severity = Literal["info", "medium", "high", "critical"]
MismatchKind = Literal[
    "po_not_found", "wrong_item", "quantity", "price", "extra_line", "missing_line", "date"
]
CheckStatus = Literal["ok", "mismatch", "unknown", "info"]
Verdict = Literal["matched", "mismatch", "to_check", "not_checked"]
PriceBasis = Literal["net", "gross", "no_discount", "unknown", "inconsistent", "no_price"]
UpdateField = Literal["delivery_date", "unit_price", "quantity"]

SEVERITY_ORDER: dict[str, int] = {"info": 0, "medium": 1, "high": 2, "critical": 3}
_KIND_ORDER: dict[str, int] = {
    "po_not_found": 0,
    "wrong_item": 1,
    "quantity": 2,
    "price": 3,
    "extra_line": 4,
    "missing_line": 5,
    "date": 6,
}
_UPDATE_FIELDS = ("delivery_date", "unit_price", "quantity")
_UNREAD_UPDATE = "PDF value kept; email update not readable"
_BASIS_WHY: dict[str, str] = {
    "unknown": "a discount is given without a line amount, so the price may be gross or net",
    "inconsistent": "price × quantity does not give the line amount, with or without the discount",
}

RULE_TEXT = (
    "Lines are matched by item code (then quantity); one PO line may be confirmed as several "
    "deliveries, and several PO lines of one item confirmed as one line are compared with their "
    "sum. Dates are compared with the ORIGINAL requested date (d_original). Prices are "
    "compared net of discount (±€0.005); a lower confirmed price is a note, not a mismatch. "
    "The line amount tells whether a price is already net; a discount without a line amount is "
    "not checked. Blank or hidden quantities and prices are reported as not checked. A "
    "confirmation is matched only when quantity, price and date of every line were compared; "
    "otherwise it is to check. A ship date is compared as written (no transit days added, the "
    "default). A date on time for a later requested date the confirmation quotes is to check. "
    "A descriptive PO line (item 'D') has no code to compare: it is to check, never a missing "
    "line."
)
_NOT_IN_PDF = "not in the PDF text"


@dataclass(frozen=True)
class ConfirmationConfig:
    """The prototype's thresholds."""

    price_tolerance: float = 0.005  # EUR per unit, net of discount
    price_critical_eur: float = 500.0  # a price gap worth this much over the line is critical
    date_high_days: int = 14  # this many days late or more is high, less is medium
    # late by up to this many days is a note, not a mismatch; 0 = off (Innova sets the value)
    date_tolerance_days: int = 0
    qty_tolerance: float = 1e-6
    # price × quantity "gives" the line amount within the larger of the two
    amount_tolerance_abs: float = 0.01  # EUR
    amount_tolerance_rel: float = 0.0005  # share of the line amount


@dataclass(frozen=True)
class ConfirmationLine:
    """One line of the supplier's confirmation, as extracted (and verified, step 2)."""

    customer_item_code: str = ""  # Innova's code as printed by the supplier
    supplier_item_code: str = ""
    description: str = ""
    quantity: float | None = None
    unit_price: float | None = None
    discount_pct: float | None = None
    delivery_date: dt.date | None = None
    line_amount: float | None = None  # the line's total as printed; tells gross from net
    # set by apply_email_updates: the PDF value an email update replaced, per field
    pdf_values: tuple[tuple[str, str], ...] = ()
    email_quotes: tuple[str, ...] = ()
    # set by apply_email_updates: fields with an email update whose value could not be read
    unread_updates: tuple[str, ...] = ()
    # set by confirmation_verify and the bridge: fields cleared because they are not in the
    # PDF text (`quantity`, `unit_price`, `delivery_date`)
    unverified: tuple[str, ...] = ()
    # set by the bridge: the date as written when it is a ship date (`delivery_date` is then its
    # estimated arrival), and Innova's requested date as the confirmation quotes it
    ship_date: dt.date | None = None
    requested_date: dt.date | None = None


@dataclass(frozen=True)
class EmailUpdate:
    """A value the supplier wrote in the email body, e.g. "the 600 pieces on 23/01"."""

    field: str
    new_value: str
    item_code: str = ""
    quantity: float | None = None
    quote: str = ""


@dataclass(frozen=True)
class PoConfirmLine:
    """One PO line as the check needs it.

    `line_value` is the line's total when a source states one. The adapter must NOT fill it
    from `po_lines.line_value`: that column equals quantity × price on every line, so it would
    always say "net" and prove nothing. Without it the PO price is taken as it is; whether the
    export's `price` is net of a discount is still to confirm with Innova.
    """

    line_no: int
    item: str
    qty_ordered: float | None
    unit_price: float | None
    discount_pct: float | None
    d_original: dt.date | None
    supplier_item_code: str = ""
    line_value: float | None = None


@dataclass(frozen=True)
class Check:
    line: str
    po_line: str
    field: str
    po_value: str
    confirmed_value: str
    status: CheckStatus
    delta: str
    conf_index: int | None = None


@dataclass(frozen=True)
class Mismatch:
    kind: MismatchKind
    severity: Severity
    title: str
    detail: str
    id: str = ""
    po_line_no: tuple[int, ...] = ()
    po_value: str = ""
    confirmed_value: str = ""
    delta: str = ""
    impact_eur: float | None = None
    days_late: int | None = None
    conf_index: int | None = None
    qty: float | None = None
    quote: str = ""


@dataclass(frozen=True)
class Totals:
    po_value: float
    confirmed_value: float
    difference: float
    has_prices: bool
    complete: bool


@dataclass(frozen=True)
class ConfirmationResult:
    """`matched` = no mismatch and no check `unknown`; `to_check` = no mismatch, a value
    compared, and at least one check `unknown` (a key value not compared); `not_checked` = no
    mismatch, and no check that compared a value (status `ok` or `info`).

    `text_verified` False = the values were not checked against the PDF text (a scanned PDF);
    they are compared all the same and the verdict does not depend on it."""

    verdict: Verdict
    severity: Severity | None
    confirmation_lines: tuple[ConfirmationLine, ...]
    checks: tuple[Check, ...]
    mismatches: tuple[Mismatch, ...]
    notes: tuple[str, ...]
    totals: Totals
    n_ok: int  # checks with status `ok`
    n_unknown: int  # checks with status `unknown`
    text_verified: bool = True
    rule: str = RULE_TEXT


@dataclass
class _Pair:
    po: PoConfirmLine
    conf: list[int]
    split: bool
    # several PO lines of one item confirmed as one line: the lines `po` sums (else empty)
    merged: tuple[PoConfirmLine, ...] = ()


@dataclass
class _Acc:
    """What one compare run collects."""

    checks: list[Check] = field(default_factory=list)
    mismatches: list[Mismatch] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    hidden_qty: list[str] = field(default_factory=list)
    no_price: list[str] = field(default_factory=list)
    po_total: float = 0.0
    conf_total: float = 0.0
    complete: bool = True
    dated: list[tuple[dt.date, dt.date, int]] = field(default_factory=list)


# --- parsing and display ----------------------------------------------------------------------


def norm_code(code: object) -> str:
    """Upper-case, drop spaces and a leading '*': '*ab-12/0 ' -> 'AB-12/0'."""
    return re.sub(r"\s+", "", str(code or "")).lstrip("*").upper()


def base_code(code: object) -> str:
    """Also drop a revision suffix: 'AB-12/0' -> 'AB-12', 'X77_05' -> 'X77'."""
    return re.sub(r"[/_]\d{1,3}$", "", norm_code(code))


def is_placeholder_item(item: object) -> bool:
    """A one-letter item code: Innova's placeholder for a descriptive (free-text) PO line ("D",
    about 15 % of the PO lines). It names no article, so no supplier code can be compared."""
    code = norm_code(item)
    return len(code) == 1 and code.isalpha()


_CODE_PARTS = re.compile(r"[\s/,;|]+")


def parse_date(value: object) -> dt.date | None:
    """A date from ISO or day-first text (`/`, `.`, `-`); None when it is not one."""
    if not value:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def to_float(value: object) -> float | None:
    """A number from text with either decimal mark ('1.234,56', '12,5', '€ 3.10')."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip().replace("€", "").replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def fmt_date(d: dt.date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def fmt_eur(v: float | None) -> str:
    if v is None:
        return "—"
    sign = "-" if v < 0 else ""
    return f"{sign}€{abs(v):,.2f}"


def fmt_qty(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.3f}"


def net_unit_price(
    price: float | None,
    discount: float | None,
    amount: float | None,
    qty: float | None,
    cfg: ConfirmationConfig,
) -> tuple[float | None, PriceBasis]:
    """The unit price net of discount, and the basis that says so.

    With a line amount and a quantity, the amount decides: price × quantity gives it -> the
    price is already net (`net`); the discounted price × quantity gives it -> `gross`; neither
    -> None (`inconsistent`, which also catches a misread number). Without them: no discount ->
    the price as it is (`no_discount`); a discount -> None (`unknown`), because applying it to
    a price that is already net would discount twice. A blank or zero amount or quantity
    counts as not stated. No price -> None (`no_price`).
    """
    if price is None:
        return None, "no_price"
    if amount and qty:
        tolerance = max(cfg.amount_tolerance_abs, cfg.amount_tolerance_rel * abs(amount))
        readings: tuple[tuple[float, PriceBasis], ...] = (
            (price, "net"),
            (price * (1 - (discount or 0) / 100), "gross"),
        )
        for net, basis in readings:
            # rounded so that a gap of exactly one cent passes whatever its binary form
            if round(abs(net * qty - amount), 6) <= tolerance:
                return net, basis
        return None, "inconsistent"
    if discount:
        return None, "unknown"
    return price, "no_discount"


def _price_text(net: float | None, basis: PriceBasis, blank: str) -> str:
    if net is not None:
        return fmt_eur(net)
    return blank if basis == "no_price" else "net price not known"


def _basis_note(acc: "_Acc", line_label: str, item: str, side: str, basis: PriceBasis) -> None:
    """Say once why a price that is there was not checked."""
    note = (
        f"{line_label} ({item}): the net price on the {side} is not known (basis `{basis}`: "
        f"{_BASIS_WHY[basis]}); price not checked."
    )
    if note not in acc.notes:
        acc.notes.append(note)


def _known(v: float | None) -> float | None:
    """A quantity or price of 0 or blank counts as 'not stated' (hidden values print as 0)."""
    return v if v not in (None, 0.0) else None


# --- email updates ----------------------------------------------------------------------------


# Step 3 · PO line:
def apply_email_updates(
    lines: Sequence[ConfirmationLine], updates: Sequence[EmailUpdate]
) -> tuple[list[ConfirmationLine], list[str]]:
    """Apply what the supplier wrote in the email on top of the PDF values.

    An update goes to the one line with its item code (any line when it names none), narrowed by
    its quantity when given. An update whose value cannot be read changes no value: the line
    keeps the PDF value and gets the field in `unread_updates`. Returns the updated lines and
    notes for updates that could not be placed, have an unknown field or an unreadable value.
    """
    out = list(lines)
    notes: list[str] = []
    for upd in updates:
        if upd.field not in _UPDATE_FIELDS:
            notes.append(f"Ignored email update with unknown field '{upd.field}'.")
            continue
        code = base_code(upd.item_code)
        cands = [
            i
            for i, ln in enumerate(out)
            if not code
            or code in (base_code(ln.customer_item_code), base_code(ln.supplier_item_code))
        ]
        if upd.quantity is not None:
            exact = [i for i in cands if out[i].quantity == upd.quantity]
            cands = exact or cands
        if len(cands) != 1:
            notes.append(
                f"Email update '{upd.quote}' could not be matched to exactly one confirmation line."
            )
            continue
        ln = out[cands[0]]
        new_date = parse_date(upd.new_value) if upd.field == "delivery_date" else None
        new_number = None if upd.field == "delivery_date" else to_float(upd.new_value)
        if new_date is None and new_number is None:
            notes.append(
                f"Email update '{upd.quote}' has a value that could not be read; the PDF value "
                "is kept."
            )
            if upd.field not in ln.unread_updates:
                out[cands[0]] = replace(ln, unread_updates=(*ln.unread_updates, upd.field))
            continue
        if upd.field == "delivery_date":
            old_text = fmt_date(ln.delivery_date)
            ln = replace(ln, delivery_date=new_date)
        elif upd.field == "unit_price":
            old_text = "" if ln.unit_price is None else f"{ln.unit_price:g}"
            ln = replace(ln, unit_price=new_number)
        else:
            old_text = "" if ln.quantity is None else f"{ln.quantity:g}"
            ln = replace(ln, quantity=new_number)
        out[cands[0]] = replace(
            ln,
            pdf_values=(*ln.pdf_values, (upd.field, old_text)),
            email_quotes=(*ln.email_quotes, upd.quote),
        )
    return out, notes


# --- matching ---------------------------------------------------------------------------------


def _po_key_of(cl: ConfirmationLine, po_lines: Sequence[PoConfirmLine]) -> str | None:
    """Which PO item a confirmation line refers to: Innova code first, then supplier code, then
    a PO item code written as one part of either code field ("123456789 / <PO item>": the
    supplier prints both codes in one column). Placeholder items never match a part."""
    po_items = {base_code(pl.item) for pl in po_lines}
    cust = base_code(cl.customer_item_code)
    if cust and cust in po_items:
        return cust
    supp = base_code(cl.supplier_item_code)
    if supp:
        for pl in po_lines:
            if base_code(pl.supplier_item_code) == supp:
                return base_code(pl.item)
    coded = {base_code(pl.item) for pl in po_lines if not is_placeholder_item(pl.item)}
    for field_text in (cl.customer_item_code, cl.supplier_item_code):
        for part in _CODE_PARTS.split(str(field_text or "")):
            if part and base_code(part) in coded:
                return base_code(part)
    return None


def _match(
    conf_lines: Sequence[ConfirmationLine],
    po_lines: Sequence[PoConfirmLine],
    cfg: ConfirmationConfig,
) -> tuple[list[_Pair], list[int], list[PoConfirmLine]]:
    """Pairs per item, the confirmation lines not on the PO, the PO lines not confirmed."""
    keys = [_po_key_of(cl, po_lines) for cl in conf_lines]
    pairs: list[_Pair] = []
    extra = [i for i, k in enumerate(keys) if k is None]
    missing: list[PoConfirmLine] = []
    for key in dict.fromkeys(base_code(pl.item) for pl in po_lines):
        p_left = [pl for pl in po_lines if base_code(pl.item) == key]
        c_left = [i for i, k in enumerate(keys) if k == key]
        # 1) exact quantity matches
        for i in list(c_left):
            q = _known(conf_lines[i].quantity)
            hit = next(
                (j for j, pl in enumerate(p_left) if q is not None and pl.qty_ordered == q), None
            )
            if hit is not None:
                pairs.append(_Pair(p_left.pop(hit), [i], False))
                c_left.remove(i)
        # 2) one PO line confirmed as several deliveries
        if len(p_left) == 1 and len(c_left) > 1:
            qs = [_known(conf_lines[i].quantity) for i in c_left]
            known = [q for q in qs if q is not None]
            if len(known) < len(qs) or (
                abs(sum(known) - (p_left[0].qty_ordered or 0)) < cfg.qty_tolerance
            ):
                pairs.append(_Pair(p_left[0], c_left, True))
                continue
        # 2b) several PO lines of the item confirmed as ONE line: compared with their sum
        if len(c_left) == 1 and len(p_left) > 1:
            pairs.append(_Pair(_merged_po_line(p_left), c_left, False, tuple(p_left)))
            continue
        # 3) pair the rest in order
        for pl, i in zip(p_left, c_left, strict=False):
            pairs.append(_Pair(pl, [i], False))
        missing += p_left[len(c_left) :]
        extra += c_left[len(p_left) :]
    pairs.sort(key=lambda p: min(p.conf))
    return pairs, sorted(extra), missing


def _merged_po_line(lines: Sequence[PoConfirmLine]) -> PoConfirmLine:
    """Several PO lines of one item as one: quantities (and stated values) summed, the earliest
    requested date (the first need), a price or discount only when every line has the same."""

    def same(values: Sequence[float | None]) -> float | None:
        return values[0] if len(set(values)) == 1 else None

    qtys = [pl.qty_ordered for pl in lines]
    values = [pl.line_value for pl in lines]
    dates = [pl.d_original for pl in lines if pl.d_original is not None]
    return replace(
        lines[0],
        qty_ordered=sum(q for q in qtys if q is not None) if None not in qtys else None,
        unit_price=same([pl.unit_price for pl in lines]),
        discount_pct=same([pl.discount_pct for pl in lines]),
        d_original=min(dates) if dates else None,
        line_value=sum(v for v in values if v is not None) if None not in values else None,
    )


def _line_name(cl: ConfirmationLine) -> str:
    for code in (norm_code(cl.customer_item_code), norm_code(cl.supplier_item_code)):
        if len(code) > 2:
            return code
    return (cl.description or "line").strip()


# --- the check --------------------------------------------------------------------------------


# Step 3 · PO line:
def check_confirmation(
    lines: Sequence[ConfirmationLine],
    po_lines: Sequence[PoConfirmLine] | None,
    email_updates: Sequence[EmailUpdate] = (),
    verify_notes: Sequence[str] = (),
    po_number: str = "",
    cfg: ConfirmationConfig | None = None,
    text_verified: bool = True,
) -> ConfirmationResult:
    """Compare a confirmation with its PO. `po_lines` None = the PO was not found.

    `text_verified` is the verify step's `text_layer`; it is carried to the result unchanged.
    """
    cfg = cfg or ConfirmationConfig()
    conf_lines, update_notes = apply_email_updates(lines, email_updates)
    acc = _Acc(notes=[*update_notes, *verify_notes])

    if po_lines is None:
        acc.mismatches.append(
            Mismatch(
                "po_not_found",
                "critical",
                "Purchase order not found",
                f"No purchase order {po_number} was found in the database.",
                id="M1",
            )
        )
        return _result(conf_lines, acc, text_verified)

    pairs, extra_idx, missing = _match(conf_lines, po_lines, cfg)
    placeholders = [pl for pl in missing if is_placeholder_item(pl.item)]
    missing = [pl for pl in missing if not is_placeholder_item(pl.item)]
    # with no coded PO line left, the one unmatched confirmation line can only be the
    # descriptive line (it has no code to match by)
    if not missing and len(extra_idx) == 1 and len(placeholders) == 1:
        pl = placeholders.pop()
        pairs.append(_Pair(pl, extra_idx, False))
        acc.notes.append(
            f"PO line {pl.line_no} is a descriptive line (item {pl.item}): it was paired with the "
            "only confirmation line not matched by code."
        )
        extra_idx = []
    for pl in placeholders:
        acc.checks.append(
            Check(
                f"{fmt_qty(pl.qty_ordered)} pcs {pl.item}",
                f"PO line {pl.line_no}",
                "Item",
                pl.item,
                "not compared",
                "unknown",
                "descriptive PO line",
            )
        )
        acc.notes.append(
            f"PO line {pl.line_no} is a descriptive line (item {pl.item}, no article code): "
            "whether it is confirmed cannot be checked by code."
        )
        acc.complete = False
    for pair in pairs:
        _check_pair(pair, conf_lines, acc, cfg)

    for i in extra_idx:
        cl = conf_lines[i]
        q = _known(cl.quantity)
        qty_txt = f"{fmt_qty(q)} pcs " if q else "a "
        acc.mismatches.append(
            Mismatch(
                "extra_line",
                "high",
                f"{_line_name(cl)} is not on the PO",
                f"The confirmation has {qty_txt}line '{cl.description or _line_name(cl)}' that "
                "is not on this purchase order.",
                conf_index=i,
                confirmed_value=_line_name(cl),
                qty=q,
            )
        )
        acc.complete = False
    for pl in missing:
        acc.mismatches.append(
            Mismatch(
                "missing_line",
                "high",
                f"PO line {pl.line_no} ({pl.item}) is not on the confirmation",
                f"{fmt_qty(pl.qty_ordered)} pcs {pl.item} requested for "
                f"{fmt_date(pl.d_original)} were not confirmed.",
                po_line_no=(pl.line_no,),
                po_value=pl.item,
                qty=pl.qty_ordered,
            )
        )

    for a in acc.dated:
        for b in acc.dated:
            if a[0] < b[0] and a[1] > b[1]:
                acc.notes.append(
                    f"Order of deliveries is reversed: PO line {a[2]} is needed first "
                    f"({fmt_date(a[0])}) but is confirmed after PO line {b[2]} "
                    f"({fmt_date(a[1])} vs {fmt_date(b[1])})."
                )
    if acc.hidden_qty:
        acc.notes.append(
            f"Quantity not readable (blank or hidden) on {len(acc.hidden_qty)} line(s), so not "
            f"checked: {', '.join(acc.hidden_qty)}."
        )
    if acc.no_price:
        acc.notes.append(
            f"Neither the PO nor the confirmation has a price on {len(acc.no_price)} line(s); "
            "prices not checked."
        )
    acc.mismatches = _merge(_detect_wrong_item(acc.mismatches, conf_lines), cfg)
    return _result(conf_lines, acc, text_verified)


def _check_pair(
    pair: _Pair,
    conf_lines: Sequence[ConfirmationLine],
    acc: _Acc,
    cfg: ConfirmationConfig,
) -> None:
    pl = pair.po
    line_nos = tuple(p.line_no for p in pair.merged) or (pl.line_no,)
    line_label = (
        f"PO lines {'+'.join(map(str, line_nos))}" if pair.merged else f"PO line {pl.line_no}"
    )
    if pair.merged:
        acc.notes.append(
            f"{line_label} ({pl.item}) are confirmed as one line: the quantities are summed and "
            "the date is compared with the earliest requested date."
        )
        if pl.unit_price is None and any(p.unit_price is not None for p in pair.merged):
            acc.notes.append(
                f"{line_label}: the PO lines have different prices; price not checked."
            )
    pq = pl.qty_ordered
    po_net, po_basis = net_unit_price(
        _known(pl.unit_price), pl.discount_pct, pl.line_value, pq, cfg
    )
    if po_net is not None and pq:
        acc.po_total += po_net * pq
    else:
        acc.complete = False
    if po_basis in _BASIS_WHY:
        _basis_note(acc, line_label, pl.item, "PO", po_basis)
    req = pl.d_original
    qs = [_known(conf_lines[i].quantity) for i in pair.conf]
    first = pair.conf[0]

    # quantity, summed when the PO line is split into several deliveries
    label = f"{fmt_qty(pq)} pcs {pl.item}"
    split_txt = f" (split over {len(qs)} deliveries)" if pair.split else ""
    known_qs = [q for q in qs if q is not None]
    if len(known_qs) < len(qs):
        acc.hidden_qty.append(f"{line_label} {pl.item}")
        acc.checks.append(
            Check(
                label,
                line_label,
                "Quantity",
                fmt_qty(pq),
                (
                    _NOT_IN_PDF
                    if any("quantity" in conf_lines[i].unverified for i in pair.conf)
                    else "not readable"
                )
                + split_txt,
                "unknown",
                "",
                first,
            )
        )
        acc.complete = False
    else:
        cq = sum(known_qs)
        ok_q = pq is not None and abs(cq - pq) < cfg.qty_tolerance
        delta = f"{cq - (pq or 0):+,.0f} pcs"
        unread = any("quantity" in conf_lines[i].unread_updates for i in pair.conf)
        status: CheckStatus = "mismatch" if not ok_q else "unknown" if unread else "ok"
        remark = {"ok": "", "unknown": _UNREAD_UPDATE, "mismatch": delta}[status]
        acc.checks.append(
            Check(
                label,
                line_label,
                "Quantity",
                fmt_qty(pq),
                fmt_qty(cq) + split_txt,
                status,
                remark,
                first,
            )
        )
        if not ok_q:
            acc.mismatches.append(
                Mismatch(
                    "quantity",
                    "high",
                    f"Quantity differs on {line_label} ({pl.item})",
                    f"PO {fmt_qty(pq)} pcs, confirmed {fmt_qty(cq)} pcs{split_txt}.",
                    po_line_no=line_nos,
                    po_value=fmt_qty(pq),
                    confirmed_value=fmt_qty(cq),
                    delta=delta,
                )
            )

    for i, q in zip(pair.conf, qs, strict=True):
        cl = conf_lines[i]
        sub = f"{fmt_qty(q)} pcs {pl.item}" if q else label
        _check_price(cl, i, q, pq, po_net, po_basis, sub, line_label, line_nos, pl, acc, cfg)
        split = pair.split or bool(pair.merged)
        _check_date(cl, i, q, req, sub, line_label, line_nos, pl, split, acc, cfg)


def _check_price(
    cl: ConfirmationLine,
    i: int,
    q: float | None,
    pq: float | None,
    po_net: float | None,
    po_basis: PriceBasis,
    sub: str,
    line_label: str,
    line_nos: tuple[int, ...],
    pl: PoConfirmLine,
    acc: _Acc,
    cfg: ConfirmationConfig,
) -> None:
    """Unit price, net of discount."""
    # the printed amount belongs to the PDF price and quantity, not to ones the email replaced
    amended = any(f in ("unit_price", "quantity") for f, _ in cl.pdf_values)
    cf_net, cf_basis = net_unit_price(
        _known(cl.unit_price), cl.discount_pct, None if amended else cl.line_amount, q, cfg
    )
    if cf_net is not None and q:
        acc.conf_total += cf_net * q
    else:
        acc.complete = False
    if cf_basis == "no_price" and po_basis == "no_price":
        acc.no_price.append(line_label)
    elif cf_net is None or po_net is None:
        acc.checks.append(
            Check(
                sub,
                line_label,
                "Unit price",
                _price_text(po_net, po_basis, "no price on PO"),
                _price_text(
                    cf_net, cf_basis, _NOT_IN_PDF if "unit_price" in cl.unverified else "not stated"
                ),
                "unknown",
                "",
                i,
            )
        )
        if po_basis == "no_price" and cf_net is not None:
            acc.notes.append(
                f"{line_label}: the PO has no price; the supplier confirmed {fmt_eur(cf_net)}/pc."
            )
        if cf_basis in _BASIS_WHY:
            _basis_note(acc, line_label, pl.item, "confirmation", cf_basis)
    else:
        diff = cf_net - po_net
        qty_for_value = q or pq or 0
        if diff <= cfg.price_tolerance and "unit_price" in cl.unread_updates:
            acc.checks.append(
                Check(
                    sub,
                    line_label,
                    "Unit price",
                    fmt_eur(po_net),
                    fmt_eur(cf_net),
                    "unknown",
                    _UNREAD_UPDATE,
                    i,
                )
            )
        elif abs(diff) <= cfg.price_tolerance:
            acc.checks.append(
                Check(sub, line_label, "Unit price", fmt_eur(po_net), fmt_eur(cf_net), "ok", "", i)
            )
        elif diff < 0:
            acc.checks.append(
                Check(
                    sub,
                    line_label,
                    "Unit price",
                    fmt_eur(po_net),
                    fmt_eur(cf_net),
                    "info",
                    "lower than PO",
                    i,
                )
            )
            acc.notes.append(
                f"{line_label} ({pl.item}): the supplier confirmed a LOWER price than the PO "
                f"({fmt_eur(cf_net)} vs {fmt_eur(po_net)}). Probably an error in Innova's PO: "
                "correct the PO price in the ERP."
            )
        else:
            impact = diff * qty_for_value
            acc.checks.append(
                Check(
                    sub,
                    line_label,
                    "Unit price",
                    fmt_eur(po_net),
                    fmt_eur(cf_net),
                    "mismatch",
                    f"+{fmt_eur(diff)}/pc",
                    i,
                )
            )
            acc.mismatches.append(
                Mismatch(
                    "price",
                    "critical" if impact >= cfg.price_critical_eur else "high",
                    f"Price differs on {line_label}",
                    f"PO {fmt_eur(po_net)}/pc, confirmed {fmt_eur(cf_net)}/pc on "
                    f"{fmt_qty(qty_for_value)} pcs.",
                    po_line_no=line_nos,
                    po_value=fmt_eur(po_net),
                    confirmed_value=fmt_eur(cf_net),
                    delta=f"+{fmt_eur(impact)}",
                    impact_eur=round(impact, 2),
                )
            )


def _check_date(
    cl: ConfirmationLine,
    i: int,
    q: float | None,
    req: dt.date | None,
    sub: str,
    line_label: str,
    line_nos: tuple[int, ...],
    pl: PoConfirmLine,
    split: bool,
    acc: _Acc,
    cfg: ConfirmationConfig,
) -> None:
    """Delivery date vs the ORIGINAL requested date `d_original`."""
    cdate = cl.delivery_date
    src = " (from the email)" if any(f == "delivery_date" for f, _ in cl.pdf_values) else ""
    if cdate is None:
        stated = _NOT_IN_PDF if "delivery_date" in cl.unverified else "not stated"
        acc.checks.append(
            Check(sub, line_label, "Delivery date", fmt_date(req), stated, "unknown", "", i)
        )
        return
    if req is None:
        acc.checks.append(
            Check(
                sub,
                line_label,
                "Delivery date",
                "no date on PO",
                fmt_date(cdate) + src,
                "unknown",
                "",
                i,
            )
        )
        return
    days = (cdate - req).days
    tolerated = 0 < days <= cfg.date_tolerance_days
    if (days <= 0 or tolerated) and "delivery_date" in cl.unread_updates:
        acc.checks.append(
            Check(
                sub,
                line_label,
                "Delivery date",
                fmt_date(req),
                fmt_date(cdate) + src,
                "unknown",
                _UNREAD_UPDATE,
                i,
            )
        )
        return
    assumed = _late_by_assumption(cl, cdate, req) if days > 0 and not tolerated else None
    if assumed is not None:
        remark, note = assumed
        acc.checks.append(
            Check(
                sub,
                line_label,
                "Delivery date",
                fmt_date(req),
                fmt_date(cdate) + src,
                "unknown",
                remark,
                i,
            )
        )
        acc.notes.append(f"{line_label}: {note}")
        return
    acc.checks.append(
        Check(
            sub,
            line_label,
            "Delivery date",
            fmt_date(req),
            fmt_date(cdate) + src,
            "ok" if days <= 0 else "info" if tolerated else "mismatch",
            "on time"
            if days == 0
            else f"{days:+d} days" + (" (within tolerance)" if tolerated else ""),
            i,
        )
    )
    if tolerated:
        acc.notes.append(
            f"{line_label} is confirmed {days} days later than requested, within the "
            f"{cfg.date_tolerance_days}-day tolerance."
        )
    elif days > 0:
        acc.mismatches.append(
            Mismatch(
                "date",
                "high" if days >= cfg.date_high_days else "medium",
                f"{fmt_qty(q) if q else 'Some'} pcs {pl.item} are {days} days late",
                f"Requested {fmt_date(req)}, confirmed {fmt_date(cdate)}{src}.",
                po_line_no=line_nos,
                po_value=fmt_date(req),
                confirmed_value=fmt_date(cdate),
                delta=f"+{days} days",
                days_late=days,
                quote=" / ".join(x for x in cl.email_quotes if x),
            )
        )
    elif days < 0:
        acc.notes.append(f"{line_label} is confirmed {-days} days earlier than requested.")
    if not split:
        acc.dated.append((req, cdate, pl.line_no))


def _late_by_assumption(
    cl: ConfirmationLine, cdate: dt.date, req: dt.date
) -> tuple[str, str] | None:
    """(remark, note) when a date later than `d_original` is late only by what we assume, not
    by what the supplier wrote; None when it is a real slip. Not for a date from the email.
    The ship-date case needs ship days > 0 (with CONFIRMATION_SHIP_DAYS = 0 the arrival is the
    ship date)."""
    if any(f == "delivery_date" for f, _ in cl.pdf_values):
        return None
    quoted = cl.requested_date if cl.requested_date and cl.requested_date > req else None
    if quoted is not None and cdate <= quoted:
        return (
            "on time for the requested date on the confirmation",
            f"confirmed for {fmt_date(cdate)}, on time for the requested date the confirmation "
            f"quotes ({fmt_date(quoted)}), {(quoted - req).days} days after the PO's original "
            f"date {fmt_date(req)}: the order was probably re-dated; check the date with the "
            "buyer.",
        )
    limit = quoted or req
    if cl.ship_date is not None and cl.ship_date <= limit:
        return (
            "shipped by the requested date; arrival estimated",
            f"the supplier ships on {fmt_date(cl.ship_date)}, by the requested date "
            f"{fmt_date(limit)}; the arrival {fmt_date(cdate)} is our estimate (ship date + "
            "transit days), so it is late only by the assumed transit time: check the delivery "
            "terms.",
        )
    return None


def _detect_wrong_item(
    mismatches: list[Mismatch], conf_lines: Sequence[ConfirmationLine]
) -> list[Mismatch]:
    """An extra confirmation line + one missing PO line with the same quantity = wrong item."""
    out = list(mismatches)
    for e in [m for m in mismatches if m.kind == "extra_line" and m.qty]:
        same = [j for j, m in enumerate(out) if m.kind == "missing_line" and m.qty == e.qty]
        if len(same) != 1 or e.conf_index is None:
            continue
        m = out[same[0]]
        cl = conf_lines[e.conf_index]
        line_no = m.po_line_no[0]
        out[out.index(e)] = Mismatch(
            "wrong_item",
            "high",
            f"Wrong item confirmed for PO line {line_no}",
            f"The confirmation lists {fmt_qty(e.qty)} pcs of {e.confirmed_value} "
            f"({norm_code(cl.supplier_item_code)}), but PO line {line_no} is "
            f"{fmt_qty(m.qty)} pcs of {m.po_value}. Same quantity, different article: most "
            "likely the wrong code.",
            po_line_no=m.po_line_no,
            po_value=m.po_value,
            confirmed_value=e.confirmed_value,
            delta="wrong item",
            conf_index=e.conf_index,
        )
        del out[same[0]]
    return out


def _merge(mismatches: list[Mismatch], cfg: ConfirmationConfig) -> list[Mismatch]:
    """Show one problem repeated on several lines once (same price gap or same date slip),
    then sort by severity and kind and number them M1, M2, ..."""

    def key(m: Mismatch) -> tuple[str, str, str] | None:
        return (m.kind, m.po_value, m.confirmed_value) if m.kind in ("price", "date") else None

    groups: dict[tuple[str, str, str], list[int]] = {}
    for j, m in enumerate(mismatches):
        if (k := key(m)) is not None:
            groups.setdefault(k, []).append(j)
    out: list[Mismatch] = []
    for j, m in enumerate(mismatches):
        k = key(m)
        if k is None:
            out.append(m)
            continue
        group = groups[k]
        if j != group[0]:
            continue
        if len(group) > 1:
            line_nos = tuple(n for g in group for n in mismatches[g].po_line_no)
            lines_txt = ", ".join(map(str, line_nos))
            if m.kind == "price":
                impact = round(sum(mismatches[g].impact_eur or 0.0 for g in group), 2)
                m = replace(
                    m,
                    severity="critical" if impact >= cfg.price_critical_eur else "high",
                    title=f"Price differs on {len(group)} lines",
                    detail=f"PO {m.po_value}/pc, confirmed {m.confirmed_value}/pc on PO lines "
                    f"{lines_txt}.",
                    po_line_no=line_nos,
                    delta=f"+{fmt_eur(impact)}",
                    impact_eur=impact,
                )
            else:
                m = replace(
                    m,
                    title=f"{len(group)} lines are {m.days_late} days late",
                    detail=f"Requested {m.po_value}, confirmed {m.confirmed_value} on PO lines "
                    f"{lines_txt}.",
                    po_line_no=line_nos,
                )
        out.append(m)
    out.sort(key=lambda m: (-SEVERITY_ORDER[m.severity], _KIND_ORDER.get(m.kind, 9)))
    return [replace(m, id=f"M{n}") for n, m in enumerate(out, 1)]


def _result(
    conf_lines: Sequence[ConfirmationLine], acc: _Acc, text_verified: bool
) -> ConfirmationResult:
    severity = max(
        (m.severity for m in acc.mismatches), key=lambda s: SEVERITY_ORDER[s], default=None
    )
    has_prices = acc.po_total > 0 or acc.conf_total > 0
    verdict: Verdict
    if acc.mismatches:
        verdict = "mismatch"
    elif not any(c.status in ("ok", "info") for c in acc.checks):
        verdict = "not_checked"
    elif any(c.status == "unknown" for c in acc.checks):
        verdict = "to_check"  # a key value was not compared: never "matched"
    else:
        verdict = "matched"
    return ConfirmationResult(
        verdict=verdict,
        severity=severity,
        confirmation_lines=tuple(conf_lines),
        checks=tuple(acc.checks),
        mismatches=tuple(acc.mismatches),
        notes=tuple(acc.notes),
        totals=Totals(
            po_value=round(acc.po_total, 2),
            confirmed_value=round(acc.conf_total, 2),
            difference=round(acc.conf_total - acc.po_total, 2),
            has_prices=has_prices,
            complete=acc.complete and has_prices,
        ),
        n_ok=sum(c.status == "ok" for c in acc.checks),
        n_unknown=sum(c.status == "unknown" for c in acc.checks),
        text_verified=text_verified,
    )
