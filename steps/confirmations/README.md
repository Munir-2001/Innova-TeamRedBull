# steps/confirmations: order confirmations (not wired yet)

A separate feature from the delays: read the order confirmations suppliers send as PDFs, and later compare them with Innova's purchase orders. Nothing here touches the delay pipeline or the impact engine.

## What it does (step 2 of 6, corrected after the real runs and the test on 35 documents)

| File | What |
|---|---|
| `schema.py` | The reading the model returns: per document (type: order_confirmation, delivery_note, invoice, quote, innova_purchase_order, email, other; supplier number and date, revision, every header reference with the label written next to it, currency) and per line (Innova and supplier item, quantity, unit, price, discount, amount, date with its label and kind, requested date, evidence). Every value is **text as written**. No field for names, emails, phones or signatures. Tolerant: a JSON number in a text field becomes text (`from_number`), a type or kind outside the list becomes `other` / `unknown`; each such change is listed in `coerced`. |
| `prompt.py` | Prompt `conf-v5`: copy values as written, Innova's own purchase orders and printed emails get their own type, lines only from the supplier's table (never from a sentence written by Innova), every line on every page, the labels Innova's item code follows and the drawing-number rule, report every header reference with its label (do not choose), one document line = one output line, skip terms and conditions, no personal data, null only when really absent; how an Innova item code looks; what `date_label` and `date_kind` mean; two dates on a line = confirmed + requested. The user text carries only the email date (on the retry, also the Innova codes missing from the first reading). |
| `normalize.py` | Pure functions: `parse_number` (IT / EN; one separator before exactly 3 digits is `ambiguous` unless the document's style settles it), `parse_date` (the shared recogniser, exactly one date), `parse_order_ref` (number, series, date, year: "473/C", "O 2025/8036", "8036/2025", "9.146" = 9146; a number glued to letters, "AB12345", is not a reference), `ref_label_kind` (discard for standing / blanket orders such as "ordine aperto", then customer / supplier from the label table, compared normalized, customer entries first), `normalize_unit` (PZ / PCS / PEZZI / N. → NR; TH / MIGL / 1000 → NR, see `is_thousand_unit`), `innova_code` / `is_innova_item` (N + 6 digits + letter, optional 3-digit suffix, optional 4 digits before, any case; a drawing suffix "-02" / "_05" is dropped), `innova_codes_in` / `innova_bases_in` / `full_code_in` (codes written in a text), `date_kind_from_label` (ship / delivery words in the label; ritiro and pick up are ship). |
| `read.py` | `select_pdfs`: the email's own PDFs, no forwarded, too long, broken, drawings, price lists or catalogues; scans kept; most relevant first; at most 3. `read_confirmation`: one extractor call (PDFs sent as `attachment-N.pdf`), validation, normalization, and the fixes in code: Innova's order chosen among the header references by label (`order_ref`, `order_ref_source` = label / only_one / ambiguous / none), item codes fixed (`item_fix`: `swapped`, `drawing_suffix_stripped`, `from_evidence` = the full code taken from the line's evidence, `no_innova_code`; with no Innova code, an `innova_item` equal to the supplier code is cleared), thousands units converted (quantity × 1000, `unit_price_per_piece`, `unit_converted`), date kind from the label when it names exactly one (`date_kind_source`), a missing date that the evidence shows flagged `missing_but_in_evidence` (not filled). **Values check** (on the PDFs' raw pdfplumber text, without spaces and case): every code, quantity, price, discount, amount and date of a line must be written there; an invented Innova code becomes the longest code of its base that is written (`not_in_pdf_base_used`) or None (`not_in_pdf_dropped`); any other invented value is flagged `not_in_pdf` and makes the document unusable (`values_not_in_pdf`). **Lines check**: every Innova code base in the same text must appear in a line read, else `lines_check = codes_missing` with `missing_codes` (`no_text` for a scan); with `retry_missing` (default) the reading is asked once more naming the missing codes and kept only if fewer are missing (`retried`, `retry_kept`, tokens added up). **Usable**: only an `order_confirmation` with lines, text to check (a scan is `no_text`), no codes missing and no invented values (`usable`, `unusable_reason`); lines are kept either way. A reading cut at `max_tokens` is asked once more for short evidence (`retried_too_long`); a failed reading has `lines_check = not_checked`. Status `ok`, `invalid_json`, `schema_error` (with `error_fields`: path and error type, never values), `extractor_error` (exception type only, plus the reason for `PdfExtractionError`: max_tokens / refusal / no_tool_use; tokens kept) or `no_pdf`. |

Each value keeps its original text and a flag: `ok`, `missing`, `ambiguous`, `unparsed`, `from_number`, `missing_but_in_evidence`.

The extractor is `steps/shared/llm/anthropic.py`: Claude Haiku on the Anthropic API, off by default (the fake answers without the network).

## What it does not do yet

- No storage: the reading is returned, not saved (step 3).
- No match with the ERP: order references and items are not checked against the purchase orders (step 3).
- A date seen only in the evidence is not filled in (step 3 decides).
- Not called by the app or the nightly run.

## How to try it

Tests (fake extractor, no network): `cd system/agent && uv run pytest tests/test_confirmations_*.py`.

On a real PDF, only after the data agreement with Innova, with the key in your shell:

```
cd system/agent
ANTHROPIC_API_KEY=... uv run python scripts/try_confirmation_reader.py --email-date 2025-11-20 path/to/confirmation.pdf
```

`--repeat N` (1 to 5) reads the same PDFs N times: stdout shows the first reading, stderr also prints per document the type, usable and reason, the lines check the number of missing codes and of values not in the PDF (never the codes or values), and whether the reading was retried; with `--repeat` it says for each header field and each line field whether it was the same every time (field names and line numbers only, never values).
