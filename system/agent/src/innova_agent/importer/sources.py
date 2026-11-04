"""Canonical column names for DATA_DIR sources.

The real export ships `emails/emails.parquet` as the raw mailbox parse (`i`, `date` as text,
`from_`, `to`); the analytics layer and the synthetic data use `email_id`, `sent_at`
(timestamp), `sender`, `recipients`. Every reader goes through these functions, so the rest of
the app only ever sees canonical names.
"""

# raw mailbox-parse column -> canonical column
EMAIL_RAW_COLUMNS = {"i": "email_id", "date": "sent_at", "from_": "sender", "to": "recipients"}


class SourceShapeError(RuntimeError):
    """A DATA_DIR file has neither the canonical nor a known raw shape."""


def canonical_emails_sql(source: str, columns: set[str]) -> str:
    """SELECT over `source` (a DuckDB table expression) exposing canonical email columns.

    `source` is built by the caller from DATA_DIR paths, never from user input.
    """
    if {"email_id", "sent_at"} <= columns:
        return f"SELECT * FROM {source}"  # noqa: S608
    if set(EMAIL_RAW_COLUMNS) <= columns:
        # ISO 8601 text with offset; unparseable values become NULL (2 empty in the export).
        return (
            'SELECT i::BIGINT AS email_id, try_cast("date" AS TIMESTAMPTZ) AS sent_at, '  # noqa: S608
            'from_ AS sender, "to" AS recipients, '
            f'* EXCLUDE (i, "date", from_, "to") FROM {source}'
        )
    raise SourceShapeError(
        "emails/emails.parquet has neither (email_id, sent_at) nor the raw mailbox columns "
        f"({', '.join(EMAIL_RAW_COLUMNS)}); found: {', '.join(sorted(columns))}"
    )
