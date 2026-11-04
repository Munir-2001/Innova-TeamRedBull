"""A `Table` as CSV or PDF bytes.

CSV: UTF-8 with a BOM (Excel opens accents right), one header row, then the rows; `;` as the
separator in Italian (Italian Excel expects it, since `,` is the decimal mark) and `,` in English.

PDF: A4 landscape, the app's neutral look (Geist, greys, hairline rules), title, filters line,
the "our estimate" note, the table with a repeated header row, and a footer with the page number.
The Geist TTF files (SIL Open Font License, `fonts/OFL.txt`) are embedded as subsets.
"""

import csv
import io
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from innova_agent.exports.labels import ROME, Lang, text
from innova_agent.exports.tables import Table

BOM = "﻿"
SEPARATOR: dict[Lang, str] = {"it": ";", "en": ","}
FONTS = Path(__file__).parent / "fonts"
FONT = "Geist"
INK = (23, 23, 23)
MUTED = (115, 115, 115)
RULE = (229, 229, 229)
HEADER_FILL = (245, 245, 245)


def to_csv(table: Table, lang: Lang) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=SEPARATOR[lang], lineterminator="\r\n")
    writer.writerow(table.headers)
    writer.writerows(table.rows)
    return (BOM + out.getvalue()).encode("utf-8")


class _Pdf(FPDF):
    def __init__(self, lang: Lang, made: str) -> None:
        super().__init__(orientation="L", unit="mm", format="A4")
        self.lang: Lang = lang
        self.made = made
        self.add_font(FONT, "", str(FONTS / "Geist-Regular.ttf"))
        self.add_font(FONT, "B", str(FONTS / "Geist-SemiBold.ttf"))
        self.set_margins(12, 12, 12)
        self.set_auto_page_break(auto=True, margin=14)

    def footer(self) -> None:
        self.set_y(-10)
        self.set_font(FONT, "", 7)
        self.set_text_color(*MUTED)
        page = f"{self.page_no()}/{{nb}}"
        self.cell(0, 4, text("footer", self.lang, at=self.made, page=page), align="R")


def to_pdf(table: Table, lang: Lang, now: datetime | None = None) -> bytes:
    made = (now or datetime.now(ROME)).astimezone(ROME).strftime("%d/%m/%Y %H:%M")
    pdf = _Pdf(lang, made)
    pdf.set_title(table.title)
    pdf.set_creator("Innova supplier follow-up")
    pdf.add_page()
    pdf.set_text_color(*INK)
    pdf.set_font(FONT, "B", 14)
    pdf.cell(0, 7, table.title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 5, table.subtitle, new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 4.5, table.note, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_text_color(*INK)
    if not table.rows:
        pdf.set_font(FONT, "", 9)
        pdf.cell(0, 6, text("empty", lang))
        return bytes(pdf.output())
    pdf.set_font(FONT, "", 7.5)
    pdf.set_draw_color(*RULE)
    heading = FontFace(emphasis="BOLD", color=INK, fill_color=HEADER_FILL)
    with pdf.table(
        col_widths=table.widths,
        headings_style=heading,
        line_height=4.2,
        borders_layout="HORIZONTAL_LINES",
        text_align="LEFT",
        repeat_headings=1,
    ) as grid:
        grid.row(table.headers)
        for row in table.rows:
            grid.row(row)
    return bytes(pdf.output())
