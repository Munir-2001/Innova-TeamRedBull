# steps/confirmations: order confirmations (not wired yet)

A separate feature from the delays: read the order confirmations suppliers send as PDFs, and later compare them with Innova's purchase orders. Nothing here touches the delay pipeline or the impact engine.

## What it does (step 2 of 6, corrected after the first real run)

| File | What |
|---|---|
| `schema.py` | The reading the model returns: per document (type, supplier number and date, revision, Innova order references, currency) and per line (Innova and supplier item, quantity, unit, price, discount, amount, date with its label and kind, requested date, evidence). Every value is **text as written**. No field for names, emails, phones or signatures. Tolerant: a JSON number in a text field becomes text (`from_number`), a type or kind outside the list becomes `other` / `unknown`; each such change is listed in `coerced`. |
| `prompt.py` | Prompt `conf-v2`: copy values as written, one document line = one output line, skip terms and conditions, no personal data, null only when really absent; how an Innova item code looks; what `date_label` and `date_kind` mean; two dates on a line = confirmed + requested. The user text carries only the email date. |
| `normalize.py` | Pure functions: `parse_number` (IT / EN; one separator before exactly 3 digits is `ambiguous` unless the document's style settles it), `parse_date` (the shared recogniser, exactly one date), `parse_order_ref` (number, series, date, year: "473/C", "O 2025/8036", "8036/2025"), `normalize_unit` (PZ / PCS / PEZZI / N. → NR), `is_innova_item` (N + 6 digits + letter, optional 3-digit suffix, optional 4 digits before), `date_kind_from_label` (ship / delivery words in the label). |
| `read.py` | `select_pdfs`: the email's own PDFs, no forwarded, too long, broken, drawings, price lists or catalogues; scans kept; most relevant first; at most 3. `read_confirmation`: one extractor call (PDFs sent as `attachment-N.pdf`), validation, normalization, and the fixes in code: swapped item codes put back (`item_fix`), date kind from the label when it names exactly one (`date_kind_source`), a missing date that the evidence shows flagged `missing_but_in_evidence` (not filled). Status `ok`, `invalid_json`, `schema_error` (with `error_fields`: path and error type, never values), `extractor_error` (exception type only) or `no_pdf`. |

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
