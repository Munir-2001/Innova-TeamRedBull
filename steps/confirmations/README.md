# steps/confirmations: order confirmations (not wired yet)

A separate feature from the delays: read the order confirmations suppliers send as PDFs, and later compare them with Innova's purchase orders. Nothing here touches the delay pipeline or the impact engine.

## What it does (step 2 of 6, corrected after two real runs)

| File | What |
|---|---|
| `schema.py` | The reading the model returns: per document (type, supplier number and date, revision, every header reference with the label written next to it, currency) and per line (Innova and supplier item, quantity, unit, price, discount, amount, date with its label and kind, requested date, evidence). Every value is **text as written**. No field for names, emails, phones or signatures. Tolerant: a JSON number in a text field becomes text (`from_number`), a type or kind outside the list becomes `other` / `unknown`; each such change is listed in `coerced`. |
| `prompt.py` | Prompt `conf-v3`: copy values as written, report every header reference with its label (do not choose), one document line = one output line, skip terms and conditions, no personal data, null only when really absent; how an Innova item code looks; what `date_label` and `date_kind` mean; two dates on a line = confirmed + requested. The user text carries only the email date. |
| `normalize.py` | Pure functions: `parse_number` (IT / EN; one separator before exactly 3 digits is `ambiguous` unless the document's style settles it), `parse_date` (the shared recogniser, exactly one date), `parse_order_ref` (number, series, date, year: "473/C", "O 2025/8036", "8036/2025"; a number glued to letters, "AB12345", is not a reference), `ref_label_kind` (customer / supplier from the label table), `normalize_unit` (PZ / PCS / PEZZI / N. → NR), `is_innova_item` (N + 6 digits + letter, optional 3-digit suffix, optional 4 digits before), `date_kind_from_label` (ship / delivery words in the label). |
| `read.py` | `select_pdfs`: the email's own PDFs, no forwarded, too long, broken, drawings, price lists or catalogues; scans kept; most relevant first; at most 3. `read_confirmation`: one extractor call (PDFs sent as `attachment-N.pdf`), validation, normalization, and the fixes in code: Innova's order chosen among the header references by label (`order_ref`, `order_ref_source` = label / only_one / ambiguous / none), swapped item codes put back (`item_fix`; with no Innova code, an `innova_item` equal to the supplier code is cleared), date kind from the label when it names exactly one (`date_kind_source`), a missing date that the evidence shows flagged `missing_but_in_evidence` (not filled). Status `ok`, `invalid_json`, `schema_error` (with `error_fields`: path and error type, never values), `extractor_error` (`error_type`: the exception class, plus the reason for a `HaikuError`, e.g. `HaikuError:refusal`, `HaikuError:api:RateLimitError:429`; never a message) or `no_pdf`. |

Each value keeps its original text and a flag: `ok`, `missing`, `ambiguous`, `unparsed`, `from_number`, `missing_but_in_evidence`.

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
