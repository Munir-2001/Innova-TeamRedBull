"""Text helpers shared by the router, the what-if parser and the validator: accent- and
case-insensitive normalisation, the month and weekday names (English and Italian), and the one
number format the templates and the validator agree on."""

import unicodedata

MONTHS: dict[str, int] = {
    **{
        name: i + 1
        for i, names in enumerate(
            (
                ("january", "jan", "gennaio", "gen"),
                ("february", "feb", "febbraio"),
                ("march", "mar", "marzo"),
                ("april", "apr", "aprile"),
                ("may", "maggio", "mag"),
                ("june", "jun", "giugno", "giu"),
                ("july", "jul", "luglio", "lug"),
                ("august", "aug", "agosto", "ago"),
                ("september", "sep", "sept", "settembre", "set"),
                ("october", "oct", "ottobre", "ott"),
                ("november", "nov", "novembre"),
                ("december", "dec", "dicembre", "dic"),
            )
        )
        for name in names
    }
}
"""Month name (normalised, full or short, en/it) -> month number."""

WEEKDAYS: dict[str, int] = {
    **{
        name: i
        for i, names in enumerate(
            (
                ("monday", "mon", "lunedi"),
                ("tuesday", "tue", "martedi"),
                ("wednesday", "wed", "mercoledi"),
                ("thursday", "thu", "giovedi"),
                ("friday", "fri", "venerdi"),
                ("saturday", "sat", "sabato"),
                ("sunday", "sun", "domenica"),
            )
        )
        for name in names
    }
}
"""Weekday name (normalised, en/it) -> `date.weekday()`."""


def normalise(text: str) -> str:
    """Lower case, accents dropped (`perché` -> `perche`, `venerdì` -> `venerdi`)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def fmt_num(value: float) -> str:
    """The template's number format: at most 3 decimals, no trailing zeros (15.0 -> `15`,
    7.5 -> `7.5`, 1.9286 -> `1.929`)."""
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text
