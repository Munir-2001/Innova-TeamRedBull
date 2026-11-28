# steps/confirmations: order confirmations (not wired yet)

A separate feature from the delays: read the order confirmations suppliers send as PDFs, and later compare them with Innova's purchase orders. Nothing here touches the delay pipeline or the impact engine.

## What it does (step 2 of 6, corrected after the real runs and the test on 35 documents)

| File | What |
|---|---|
| `schema.py` | The reading the model returns: per document (type: order_confirmation, delivery_note, invoice, quote, innova_purchase_order, email, other; supplier number and date, revision, every header reference with the label written next to it, currency) and per line (Innova and supplier item, quantity, unit, price, discount, amount, date with its label and kind, requested date, evidence). Every value is **text as written**. No field for names, emails, phones or signatures. Tolerant: a JSON number in a text field becomes text (`from_number`), a type or kind outside the list becomes `other` / `unknown`; each such change is listed in `coerced`. |
| `prompt.py` | Prompt `conf-v6`: the PDFs' text layer is given after the PDFs, page by page (use the PDF for the layout, copy every value from the text layer, a value not there is null); a document that continues on more pages repeats its header and is still one document; copy values as written, Innova's own purchase orders and printed emails get their own type, lines only from the supplier's table (never from a sentence written by Innova), every line on every page, the labels Innova's item code follows and the drawing-number rule, report every header reference with its label (do not choose), one document line = one output line, skip terms and conditions, no personal data, null only when really absent; how an Innova item code looks; what `date_label` and `date_kind` mean; two dates on a line = confirmed + requested. The user text carries the text layer of the PDFs (`text_layer`: one block per attachment and page; none for a scan) and the email date (on the retry, also the Innova codes missing from the first reading). |
| `grounding.py` | `PdfIndex(text)`: is a value written in the PDF's text layer? Per value `exact` (a whole token: a number is never found inside a longer one, a day or month of a date is not a quantity), `normalized` (the same number or date written another way: `1.250,00` = `1250` = `1,250.00`, `18/11/2025` = `2025-11-18`, thousands with a space, a decimal glued to the column before) or `ungrounded`. Numbers, dates, codes, order numbers. |
| `consensus.py` | Two readings compared field by field (`agree`): a value both give is kept, one that differs is flagged `readings_disagree` (not used, both texts kept), other lines or documents make the confirmation not usable. `read_twice` = the usual reading + one from the text layer alone. Opt-in, not the default: on the real PDFs it changed no verdict for the better (docs/reference/pdf-reading-plan.md). |
| `normalize.py` | Pure functions: `parse_number` (IT / EN; one separator before exactly 3 digits is `ambiguous` unless the document's style settles it), `parse_date` (the shared recogniser, exactly one date), `parse_order_ref` (number, series, date, year: "473/C", "O 2025/8036", "8036/2025", "9.146" = 9146; a number glued to letters, "AB12345", is not a reference), `ref_label_kind` (discard for standing / blanket orders such as "ordine aperto", then customer / supplier from the label table, compared normalized, customer entries first), `normalize_unit` (PZ / PCS / PEZZI / N. → NR; TH / MIGL / 1000 → NR, see `is_thousand_unit`), `innova_code` / `is_innova_item` (N + 6 digits + letter, optional 3-digit suffix, optional 4 digits before, any case; a drawing suffix "-02" / "_05" is dropped), `innova_codes_in` / `innova_bases_in` / `full_code_in` (codes written in a text), `date_kind_from_label` (ship / delivery words in the label; ritiro and pick up are ship). |
| `read.py` | `select_pdfs`: the email's own PDFs, no forwarded, too long, broken, drawings, price lists or catalogues; scans kept; most relevant first; at most 3. `read_confirmation`: one extractor call (PDFs sent as `attachment-N.pdf`), validation, normalization, and the fixes in code: Innova's order chosen among the header references by label (`order_ref`, `order_ref_source` = label / only_one / ambiguous / none), item codes fixed (`item_fix`: `swapped`, `drawing_suffix_stripped`, `from_evidence` = the full code taken from the line's evidence, `no_innova_code`; with no Innova code, an `innova_item` equal to the supplier code is cleared), thousands units converted (quantity × 1000, `unit_price_per_piece`, `unit_converted`), date kind from the label when it names exactly one (`date_kind_source`), a missing date that the evidence shows flagged `missing_but_in_evidence` (not filled). **Values check** (on the PDFs' raw pdfplumber text, through `grounding.PdfIndex`): every code, quantity, price, discount, amount and date of a line, and the header's order references, document number and date, must be written there (as a whole token, or the same number or date written another way); an invented Innova code becomes the longest code of its base that is written (`not_in_pdf_base_used`) or None (`not_in_pdf_dropped`); a number or date that is not written is flagged `not_in_pdf` and not used (the check sees it as unknown, so its verdict is `to_check`, never `matched`; the rest of the document is still compared); an order reference that is not written is never chosen as Innova's order; a supplier item code that is not written makes the document unusable (`values_not_in_pdf`). `values_returned` / `values_ungrounded` per document give the grounding rate. Documents with the same supplier document number and type are merged (a header repeated on each page). A text layer that is not in reading order (`scrambled`: more than half of a page's words are single characters) counts as no text. **Lines check**: every Innova code base in the same text must appear in a line read, else `lines_check = codes_missing` with `missing_codes` (`no_text` for a scan); with `retry_missing` (default) the reading is asked once more naming the missing codes and kept only if fewer are missing (`retried`, `retry_kept`, tokens added up). **Usable**: only an `order_confirmation` with lines, text to check (a scan is `no_text`), no codes missing and no invented values (`usable`, `unusable_reason`); lines are kept either way. A reading cut at `max_tokens` is asked once more for short evidence (`retried_too_long`); a failed reading has `lines_check = not_checked`. Status `ok`, `invalid_json`, `schema_error` (with `error_fields`: path and error type, never values), `extractor_error` (`error_type`: the exception class plus its reason, e.g. `HaikuError:max_tokens`, `HaikuError:refusal`, `HaikuError:api:RateLimitError:429`, `PdfExtractionError:no_tool_use`; never a message; tokens kept) or `no_pdf`. |

Each value keeps its original text and a flag: `ok`, `missing`, `ambiguous`, `unparsed`, `from_number`, `missing_but_in_evidence`, `not_in_pdf`, `readings_disagree`. Only `ok` values are compared with the order.

Sampling: Haiku 5.5 refuses `temperature` (a 400, checked 28 Nov), so readings cannot be made deterministic at the API; what keeps them stable and honest is the text layer in the prompt, the grounding and the check's `to_check` verdict.

The extractor is `HaikuProvider.extract_json_pdfs` (`steps/shared/llm/haiku.py`): Claude Haiku through the one cloud path of the app, behind the cloud guard. `FakePdfExtractor` (`steps/shared/llm/provider.py`) answers without the network. `innova_agent/agents/intake.py` wraps the reader as the Intake agent, which writes one `agent_run` audit row per reading (counts only; the entity is a hash of the PDFs sent).

## What it does not do yet

- No storage: the reading is returned, not saved (step 3).
- No match with the ERP: order references and items are not checked against the purchase orders (step 3).
- A date seen only in the evidence is not filled in (step 3 decides).
- Not called by the app or the nightly run.

## How to try it

Tests (fake extractor, no network): `cd system/agent && uv run pytest tests/test_confirmations_*.py`.

On a real PDF (live data: the data machine, or a team laptop with the PDFs under `REAL_DATA_ROOT`):

```
cd system/agent
uv sync --extra cloud        # the Anthropic SDK is an optional extra
uv run python scripts/try_confirmation_reader.py --email-date 2025-11-20 --out /path/outside/the/repo/reading.json path/to/confirmation.pdf
```

The script runs as the Intake agent and asks, in this order; a refusal is one line on stderr and exit code 2:

1. **Machine lock** on each PDF: `MACHINE=silver`, or `MACHINE=local` with the PDF under `REAL_DATA_ROOT` and outside the repo. `MACHINE=laptop` refuses.
2. **Audit database** (`DATABASE_URL`, up and migrated): one `agent_run` row per reading, entity type `confirmation`. No audit, no call.
3. **Cloud guard**, from the settings in `.env` (the key is not read from the shell by the script): `CLOUD_LLM_CONSENT` = the reference of the written permission, `CLOUD_LLM_AGENTS` contains `intake`, `ANTHROPIC_API_KEY` set. `--model` overrides `HAIKU_MODEL`.

stdout holds counts only (status, documents, lines, per field how many are present / missing, tokens). The reading itself is written only to `--out`, and a path inside the repo is refused: it holds real values.

`--repeat N` (1 to 5) reads the same PDFs N times: `--out` gets the first reading, stderr says for each header field and each line field whether it was the same every time (field names and line numbers only, never values).

The SDK client retries once (`max_retries=1`), so a reading that times out can take up to 2 × `--timeout` (default 120 s).

Stderr also prints, per reading and per document, the type, usable and reason, the lines check, the number of missing codes and of values not in the PDF (never the codes or values), and whether the reading was retried.
