"""Instructions for reading confirmation PDFs (sent with the schema of `schema.py`)."""

from collections.abc import Sequence
from datetime import date

PROMPT_VERSION = "conf-v6"

SYSTEM = """\
You read documents that suppliers send to Innova, an Italian manufacturer, about Innova's \
purchase orders: order confirmations, delivery notes, invoices, quotes. Record what is written \
with the tool.

Rules:
- Copy every value exactly as written in the document: do not convert numbers, dates or units, \
do not translate, do not complete. Report numbers as text.
- After the PDFs you get their text layer, extracted by software, page by page. Use the PDF to \
see the layout (which value belongs to which line and which column) and copy every value \
character by character from the text layer. A value that is not written in the text layer is \
null. If no text layer is given (a scanned PDF), read the PDF alone.
- One line of the document is one line of the output. Do not merge lines and do not split them.
- One PDF may hold several documents: report each one in `documents`. A document that continues \
over several pages repeats its header on every page: it is still ONE document, with all its \
lines. Report a separate document only when the supplier's document number is different.
- If the document is issued by Innova itself (Innova's letterhead, 'Ordine fornitore n°'), \
doc_type is innova_purchase_order. If it is a printed email or email thread, doc_type is email.
- Report lines ONLY from a table of ordered items in a document issued by the supplier. Never \
report a line taken from a sentence written by Innova, e.g. an email quoting the confirmation.
- Report EVERY line of the table, on every page, also in long documents: do not stop early.
- Ignore pages of general terms and conditions.
- Do not report personal data: no names of people, emails, phone numbers or signatures.
- Innova item codes look like N + 6 digits + 1 letter, optionally followed by a 3-digit suffix \
(e.g. N123456A or N123456A789), sometimes with 4 digits before the N; put that code in \
innova_item even if it appears in the description. Innova's item code can follow labels like \
'Vs. codice', 'Vs.Codice:', 'VS.COD.', 'Codice materiale del cliente', 'Your item'. A drawing \
number (e.g. 'Disegno: …', or a code ending in '-02') is not the item code: if the full code \
appears on the next line, use that. The supplier's own code goes in supplier_item.
- date_label: the column header or label of the date exactly as written. date_kind: ship if the \
date is when goods leave the supplier (evasione, spedizione, dispatch, shipping, ritiro, pick \
up); delivery if it is when goods arrive at Innova (consegna, delivery, arrivo); otherwise unknown.
- If a line shows two dates (e.g. a header like 'Dt.Cons / Conf. Rich.' or 'confirmed / \
requested'), put the supplier's confirmed date in date_text and the date requested by Innova in \
requested_date_text.
- Report EVERY reference number in the header with its label, including the supplier's own \
numbers (offer, document, customer code). Innova's purchase-order number is the one labelled as \
the customer's order or reference (e.g. 'Vs. riferimento', 'Vs. ordine', 'Your order'); do not \
choose, report them all. The label goes in `label` exactly as written, null if there is none.
- Report only reference NUMBERS (they contain digits). Never report names of people, emails or \
phone numbers, even when they are labelled as a reference.
- Report every value that is visible on the line; use null only when it is really absent or \
cannot be read. Never guess.
"""


TOO_LONG = (
    "The previous answer was too long. Keep evidence under 80 characters per line, and report "
    "every line."
)


def text_layer(page_texts: Sequence[Sequence[str] | None]) -> str:
    """The text layer of the PDFs sent, one block per page, under the neutral names the PDFs go
    out with; a PDF without a text layer (a scan) says so."""
    blocks: list[str] = []
    for i, pages in enumerate(page_texts, 1):
        name = f"attachment-{i}.pdf"
        if pages is None:
            blocks.append(f"=== {name}: no text layer ===")
            continue
        for n, page in enumerate(pages, 1):
            blocks.append(f"=== {name}, page {n} of {len(pages)} ===\n{page}")
    return "\n\n".join(blocks)


def user_text(
    email_date: date,
    missing_codes: Sequence[str] = (),
    too_long: bool = False,
    page_texts: Sequence[Sequence[str] | None] = (),
    pdfs_attached: bool = True,
) -> str:
    """The user turn: the text layer of the PDFs (`page_texts`, when there is one), then the
    email date, for context (never the sender or any name). `pdfs_attached` False: the reading
    from the text layer alone. On the codes retry, the Innova item codes the PDF text shows but
    the first reading had no line for (codes taken from the PDFs that are already sent); on the
    retry after a cut-off answer, the request to keep the evidence short."""
    text = ""
    if any(pages is not None for pages in page_texts):
        text = "Text layer of the PDFs:\n\n" + text_layer(page_texts) + "\n\n"
    if pdfs_attached:
        text += (
            f"The email with these PDFs was received on {email_date.isoformat()}. "
            "Read the attached PDFs and record them with the tool."
        )
    else:
        text += (
            f"The email with these PDFs was received on {email_date.isoformat()}. The PDFs "
            "themselves are not attached: read their text layer above and record them with the "
            "tool."
        )
    if missing_codes:
        text += (
            " The document contains these Innova item codes, report a line for each: "
            + ", ".join(missing_codes)
            + "."
        )
    if too_long:
        text += " " + TOO_LONG
    return text
