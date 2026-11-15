# steps/confirmations: order confirmations (not wired yet)

A separate feature from the delays: read the order confirmations suppliers send as PDFs, and later compare them with Innova's purchase orders. Nothing here touches the delay pipeline or the impact engine.

## What it does (step 2 of 6)

| File | What |
|---|---|
| `schema.py` | The reading the model returns: per document (type, supplier number and date, revision, Innova order references, currency) and per line (Innova and supplier item, quantity, unit, price, discount, amount, date with its label and kind, requested date, evidence). Every value is **text as written**. No field for names, emails, phones or signatures. |
| `prompt.py` | Prompt `conf-v1`: copy values as written, one document line = one output line, skip terms and conditions, no personal data, null when absent. The user text carries only the email date. |
| `normalize.py` | Pure functions: `parse_number` (IT / EN; one separator before exactly 3 digits is `ambiguous` unless the document's style settles it), `parse_date` (the shared recogniser, exactly one date), `parse_order_ref` (number, series, date), `normalize_unit` (PZ / PCS / PEZZI / N. → NR). Each value keeps its original text and a flag: `ok`, `missing`, `ambiguous`, `unparsed`. |
| `read.py` | `select_pdfs`: the email's own PDFs, no forwarded, too long, broken, drawings, price lists or catalogues; scans kept; most relevant first; at most 3. `read_confirmation`: one extractor call (PDFs sent as `attachment-N.pdf`), validation, normalization; status `ok`, `invalid_json`, `schema_error`, `extractor_error` (exception type only) or `no_pdf`. |

The extractor is `steps/shared/llm/anthropic.py`: Claude Haiku on the Anthropic API, off by default (the fake answers without the network).

## What it does not do yet

- No storage: the reading is returned, not saved (step 3).
- No match with the ERP: order references and items are not checked against the purchase orders (step 3).
- Not called by the app or the nightly run.

## How to try it

Tests (fake extractor, no network): `cd system/agent && uv run pytest tests/test_confirmations_*.py`.

On a real PDF, only after the data agreement with Innova, with the key in your shell:

```
cd system/agent
ANTHROPIC_API_KEY=... uv run python scripts/try_confirmation_reader.py --email-date 2025-11-20 path/to/confirmation.pdf
```
