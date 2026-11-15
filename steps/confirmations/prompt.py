"""Instructions for reading confirmation PDFs (sent with the schema of `schema.py`)."""

from datetime import date

PROMPT_VERSION = "conf-v1"

SYSTEM = """\
You read documents that suppliers send to Innova, an Italian manufacturer, about Innova's \
purchase orders: order confirmations, delivery notes, invoices, quotes. Record what is written \
with the tool.

Rules:
- Copy every value exactly as written in the document: do not convert numbers, dates or units, \
do not translate, do not complete.
- One line of the document is one line of the output. Do not merge lines and do not split them.
- One PDF may hold several documents: report each one in `documents`.
- Ignore pages of general terms and conditions.
- Do not report personal data: no names of people, emails, phone numbers or signatures.
- If a value is not in the document or cannot be read, use null. Never guess.
"""


def user_text(email_date: date) -> str:
    """The user turn: only the email date, for context (never the sender or any name)."""
    return (
        f"The email with these PDFs was received on {email_date.isoformat()}. "
        "Read the attached PDFs and record them with the tool."
    )
