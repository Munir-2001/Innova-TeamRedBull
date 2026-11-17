# Step 2 · Delay event: checks each value the LLM read from an order-confirmation PDF against the
#   PDF's own text layer, row by row.
# Input -> output: extracted confirmation lines + the PDF text (content order, layout order) ->
#   lines with unverifiable values cleared, an Innova code repaired from the row text, a report.
# Called by: nothing yet (issue #53: before s03_po_line/confirmation_check.py).
"""Verification of an order-confirmation reading, ported from the teammate's prototype
(`backend/app/verify.py`, `iadic/Order-Confirmations-Figma-Prototype`).

Digital PDFs contain their text. Every quantity, price and date the model reports must appear in
the text block of its own row (the row is found by the line's item codes, in document order);
otherwise it is treated as not readable (cleared to None) instead of trusting a guess. This
catches invented values, e.g. numbers blacked out in the document. A missing Innova item code,
one copied from the supplier column, or one not in the document is repaired from the text just
below the row when the row prints one ("Vs.Codice: …", "VS.COD.…" or the Innova code shape).

Text in, no PDF library: the caller passes the text layer (step 01's attachments read it). A PDF
with less than `min_text_chars` of text is treated as scanned: nothing is checked and the report
says so.
"""

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from steps.s03_po_line.confirmation_check import (
    ConfirmationLine,
    fmt_date,
    norm_code,
)


@dataclass(frozen=True)
class VerifyConfig:
    """The prototype's thresholds."""

    min_text_chars: int = 80  # below this the PDF is treated as scanned
    rows_before: int = 3  # a row's block starts this many text lines above its anchor
    rows_after: int = 4  # ... and ends this many below (exclusive), or at the next row
    min_code_len: int = 4  # shorter item codes are not used to find a row
    min_label_code_len: int = 5  # a code after "VS.COD" must be at least this long


@dataclass(frozen=True)
class VerifyReport:
    text_layer: bool
    checked: int = 0
    cleared: tuple[str, ...] = ()
    repaired: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


NO_TEXT_NOTE = (
    "The PDF has no text layer (scanned?): the values read by the model could not be checked "
    "against the document text."
)

_CODE_AFTER_LABEL = re.compile(
    r"(?:VS\.?\s*COD(?:ICE)?\.?\s*(?:ART\.?)?\s*:?\s*)([A-Z0-9][A-Z0-9_]{3,})", re.IGNORECASE
)
_INNOVA_CODE = re.compile(r"(N\d{6}[A-Z](?:_\d{1,3})?|\b\d{6}[A-Z]\b)")


def _grouped(n: int) -> str:
    """2000 -> '2\\.?000' (thousands dot optional)."""
    s = str(abs(n))
    groups: list[str] = []
    while len(s) > 3:
        groups.insert(0, s[-3:])
        s = s[:-3]
    groups.insert(0, s)
    return r"\.?".join(groups)


def number_pattern(x: float) -> re.Pattern[str]:
    """A number as a document may print it: either decimal mark, optional thousands dot."""
    ip = int(x)
    if abs(x - ip) < 1e-9:
        body = rf"{_grouped(ip)}(?:[,.]0+)?"
        return re.compile(rf"(?<![\d.,]){body}(?![\d])")
    # decimals: the digit before may belong to a neighbouring value glued on ("16/07/247,60000")
    dec = f"{x:.6f}".split(".")[1].rstrip("0")
    return re.compile(rf"(?<![.,]){_grouped(ip)}[,.]{dec}0*(?![\d])")


def date_found(d: dt.date, text: str) -> bool:
    variants = {
        d.strftime("%d/%m/%Y"),
        d.strftime("%d/%m/%y"),
        d.strftime("%d.%m.%Y"),
        d.strftime("%d.%m.%y"),
        d.strftime("%d-%m-%Y"),
        f"{d.day}/{d.month}/{d.year}",
        d.isoformat(),
    }
    return any(v in text for v in variants)


def _codes(line: ConfirmationLine, cfg: VerifyConfig) -> list[str]:
    codes = (norm_code(line.supplier_item_code), norm_code(line.customer_item_code))
    return [c for c in codes if len(c) >= cfg.min_code_len]


def _anchors(
    lines: Sequence[ConfirmationLine], text_lines: list[str], cfg: VerifyConfig
) -> list[int | None]:
    """For each confirmation line (in document order), the text line where its row is found."""
    squashed = [re.sub(r"\s+", "", t).upper() for t in text_lines]
    out: list[int | None] = []
    pos = 0
    for line in lines:
        codes = _codes(line, cfg)
        hit = (
            next(
                (i for i in range(pos, len(squashed)) if any(c in squashed[i] for c in codes)),
                None,
            )
            if codes
            else None
        )
        out.append(hit)
        if hit is not None:
            pos = hit + 1
    return out


def _region(
    i: int, anchors: list[int | None], n_lines: int, cfg: VerifyConfig
) -> tuple[int, int] | None:
    a = anchors[i]
    if a is None:
        return None
    prev = max([x for x in anchors[:i] if x is not None], default=-1)
    nxt = min([x for x in anchors[i + 1 :] if x is not None], default=n_lines)
    return max(prev + 1, a - cfg.rows_before), min(nxt, a + cfg.rows_after)


def _repair_code(block: str, cfg: VerifyConfig) -> str | None:
    m = _CODE_AFTER_LABEL.search(block)
    if m and len(m.group(1)) >= cfg.min_label_code_len:
        return m.group(1).upper()
    m = _INNOVA_CODE.search(block.upper())
    return m.group(1) if m else None


# Step 2 · Delay event:
def verify_confirmation(
    lines: Sequence[ConfirmationLine],
    text: str,
    alt_text: str = "",
    cfg: VerifyConfig | None = None,
) -> tuple[list[ConfirmationLine], VerifyReport]:
    """Check each line's values in its own row block of the PDF text.

    `text` is the content-order text layer, `alt_text` the layout-order one; a value counts as
    found when it is in the row block of either. A line whose row is not found is checked
    against the whole text.
    """
    cfg = cfg or VerifyConfig()
    if len(text.strip()) < cfg.min_text_chars:
        return list(lines), VerifyReport(text_layer=False, notes=(NO_TEXT_NOTE,))

    views = []
    for t in (text, alt_text):
        if t.strip():
            tl = t.splitlines()
            views.append((t, tl, _anchors(lines, tl, cfg)))
    squashed_all = re.sub(r"\s+", "", text + alt_text).upper()

    checked = 0
    cleared: list[str] = []
    repaired: list[str] = []
    fixed: list[ConfirmationLine] = []
    for i, line in enumerate(lines):
        blocks: list[str] = []
        afters: list[str] = []
        for t, tl, anchors in views:
            span = _region(i, anchors, len(tl), cfg)
            blocks.append("\n".join(tl[span[0] : span[1]]) if span else t)
            if span:
                afters.append("\n".join(tl[anchors[i] : span[1]]))
        name = (
            norm_code(line.customer_item_code)
            or norm_code(line.supplier_item_code)
            or line.description
        )
        where = f"line {i + 1} ({name})"
        unverified: list[str] = []
        new = line

        for field in ("quantity", "unit_price"):
            v = getattr(line, field)
            if not v:
                continue
            checked += 1
            pattern = number_pattern(v)
            if not any(pattern.search(b) for b in blocks):
                unverified.append(field)
                cleared.append(f"{where}: {field} {v:g} is not in the document text")
                new = (
                    replace(new, quantity=None)
                    if field == "quantity"
                    else replace(new, unit_price=None)
                )
        d = line.delivery_date
        if d:
            checked += 1
            if not any(date_found(d, b) for b in blocks):
                unverified.append("delivery_date")
                cleared.append(f"{where}: date {fmt_date(d)} is not in the document text")
                new = replace(new, delivery_date=None)

        # Innova code missing, copied from the supplier column, or not in the document: look
        # BELOW the row only (the block above belongs to the previous row's tail)
        cust, supp = norm_code(line.customer_item_code), norm_code(line.supplier_item_code)
        if afters and (not cust or cust == supp or cust not in squashed_all):
            fix = next((r for r in (_repair_code(a, cfg) for a in afters) if r), None)
            if fix and fix not in (cust, supp):
                repaired.append(
                    f"{where}: Innova code '{cust or '—'}' → '{fix}' (from the row text)"
                )
                new = replace(new, customer_item_code=fix)
        if unverified:
            new = replace(new, unverified=(*line.unverified, *unverified))
        fixed.append(new)

    notes: list[str] = []
    if cleared:
        notes.append(
            f"{len(cleared)} value(s) read by the model are not in the PDF text and were treated "
            "as not readable: " + "; ".join(cleared) + "."
        )
    if repaired:
        notes.append("Innova item codes corrected from the PDF text: " + "; ".join(repaired) + ".")
    return fixed, VerifyReport(
        text_layer=True,
        checked=checked,
        cleared=tuple(cleared),
        repaired=tuple(repaired),
        notes=tuple(notes),
    )
