"""Instructions for reading confirmation PDFs (sent with the schema of `schema.py`)."""

from collections.abc import Sequence
from datetime import date

PROMPT_VERSION = "conf-v5"

SYSTEM = """\
You read documents that suppliers send to Innova, an Italian manufacturer, about Innova's \
purchase orders: order confirmations, delivery notes, invoices, quotes. Record what is written \
with the tool.

Rules:
- Copy every value exactly as written in the document: do not convert numbers, dates or units, \
do not translate, do not complete. Report numbers as text.
- One line of the document is one line of the output. Do not merge lines and do not split them.
- One PDF may hold several documents: report each one in `documents`.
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


def user_text(email_date: date, missing_codes: Sequence[str] = (), too_long: bool = False) -> str:
    """The user turn: only the email date, for context (never the sender or any name). On the
    codes retry, the Innova item codes the PDF text shows but the first reading had no line for
    (codes taken from the PDFs that are already sent); on the retry after a cut-off answer, the
    request to keep the evidence short."""
    text = (
        f"The email with these PDFs was received on {email_date.isoformat()}. "
        "Read the attached PDFs and record them with the tool."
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
