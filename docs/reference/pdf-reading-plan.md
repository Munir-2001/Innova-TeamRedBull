# PDF reading of order confirmations: plan and results (28 Nov 2026)

Question from the team: *"are we sure we are reading the PDFs, no invented data?"* and *"keep
iterating until we have proper PDF reading"*. This page is the plan, then the measured results.
Counts and rates only: no value, code, name or text of a real document is written here.

## 1. Where we start (measured 28 Nov, live test)

Reader: `steps/confirmations/read.py` (`read_confirmation`), prompt `conf-v5`, model
`claude-haiku-5-5`, PDFs sent as base64 `document` blocks with one forced tool
(`steps/shared/llm/haiku.py`, `pdf_payload`). Check: `steps/s03_po_line/confirmation_bridge.py`
→ `confirmation_check.py`.

Two runs of the same 5 confirmation emails, same model, same prompt (all PDFs have a text layer):

- 3 of 5 identical.
- one 1-page PDF whose table is drawn as about nine separate boxes: one run returned no quantity
  and no unit price, and **the check said `matched` with two fields unknown**;
- one 2-page PDF with the header repeated on page 2: one run returned two documents, the second
  without lines.

Causes: (1) the model samples at the API's default temperature; (2) fragmented layouts;
(3) repeated page headers; (4) a rule of ours: the check's verdict is `matched` as soon as one
value was compared and none differs, also when key values were not compared.

What already exists (kept): every line value must be written in the PDF's text layer
(`check_values`, compared without spaces and case) and every Innova code of the text must have a
line (`check_lines`). Its limits: a short number is "found" inside any longer number ("5" in
"2025"), the header (order number, document number and date) is not checked, a number written
with another separator is a false alarm, and one value not found throws away the whole document.

## 2. Plan

### a. Determinism
- Test `temperature = 0` on the PDF call (document block + forced `tool_choice`). The provider's
  module doc already says Haiku 5.5 refuses non-default sampling values; verify it with one call
  and record the answer.
- If refused: no sampling lever exists. The levers left are the ones below: give the model the
  text to copy from (d), keep only what the PDF text confirms (b), never call unknown `matched`
  (c), and read twice and keep only what both readings agree on (e).
- `effort` is left as it is (the PDF call sends none: the model's default). It is a possible
  later lever, not changed without a measurement.

### b. Grounding ("no invented data")
New pure module `steps/confirmations/grounding.py`, used by `check_values`:
- `PdfIndex(text)`: the number tokens of the text layer (maximal runs of digits with `.` `,`
  inside; full dates are taken out first so a day or month is not a "quantity"), every reading
  of each token as a number (Italian and English separators, thousands), the full dates
  (`dd/mm/yyyy`, `dd.mm.yy`, ISO), the digit runs (order numbers), the text without spaces.
- per value, a level: `exact` (written as a whole token), `normalized` (the same number or date
  written another way: `1.250,00` = `1250` = `1,250.00`; a date in another format), `ungrounded`.
- fields checked: quantity, unit price, discount, line amount, date, requested date, Innova item,
  supplier item; and the header: every order reference number, the document number, the document
  date.
- an ungrounded **value** (quantity, price, discount, amount, date) gets the flag `not_in_pdf`
  and is not used: the check sees it as unknown. A discount or line amount that is ungrounded
  also blocks the price (the net price is computed from them). The rest of the document is
  still compared, so a real mismatch on another field is not hidden.
- an ungrounded **identity** (supplier item code; an order reference) is stricter: the supplier
  code makes the document not usable (`values_not_in_pdf`, as today: without its code a line
  cannot be paired and would show as a false "not on the PO"); an order reference that is not in
  the text is never chosen as Innova's order (`po_ref_unclear` → to check).
- the reading carries the counts (`values_returned`, `values_grounded`): the grounding rate.
- a scan (no text layer) stays as today: nothing can be checked, the document is `no_text`.

### c. Verdict safety
- Key fields of the check: **quantity, unit price, delivery date** (the three `Check` fields of
  `confirmation_check`), per paired line.
- New verdict `to_check`: no mismatch, but at least one key field of a paired line was not
  compared (blank, hidden, ungrounded, unreadable email update, unknown price basis, no value on
  the PO). `matched` = no mismatch **and every** key field of every paired line compared.
  `mismatch` wins over both (a real difference is shown even when other fields are unknown).
  `not_checked` stays for "nothing at all compared".
- The API section of a `to_check` verdict is "To check" (already the fallback of `section_of`);
  the UI gets a reason text for it. `CHECK_VERSION` goes to `check-v2` so stored readings are
  checked again.
- Table-driven tests: one row per way a key field can be unknown.

### d. Layout help
- Send the text layer with the PDF in the same call: after the PDFs, the user turn carries, per
  attachment and page, the text pdfplumber extracts (reading order). Prompt `conf-v6` says: use
  the PDF for the layout, copy every value from the text layer, a value that is not there is null.
- Repeated headers: `conf-v6` says a document that continues on more pages repeats its header and
  is still one document; a separate document only when the supplier's document number differs.
- In code as well (the model may still split): documents of one reading with the same document
  number and type are merged (lines appended in order, header references united).

### e. Two readings ("multi-reader")
- `steps/confirmations/consensus.py`, pure: two readings of the same PDFs compared field by
  field. Same number of documents and lines, lines paired in order with the same item: a value
  equal in both is accepted; a value that differs gets the flag `readings_disagree` (not used,
  unknown for the check) and both texts are kept; a different structure (documents or lines)
  makes the document not usable (`readings_disagree`).
- Second view: the text layer only (no PDF): independent of the layout rendering and cheap.
  Compared with "the same call twice".
- Measured against (a)+(b)+(d) alone: how many values a second reading takes out, how many
  verdicts change, stability of what is accepted, cost (calls, tokens). Wired into the reader
  (`readings=2`) only if it pays.

### f. Escalation to a bigger model (proposal only)
For documents still `to_check` after the above for a reading reason (not for a PO reason such as
an ambiguous order number), one more reading by a bigger model could be tried. Nothing is called
or built here: it needs the team's decision (cost, and the NDA names Claude Haiku and Gemini).

### g. Evaluation (no human labels)
- Set: the 30 confirmation emails of the 27 Nov run (43 PDFs; all with a text layer; 1 to 3
  pages), which include the 5 emails of the live test.
- Split, fixed before any new reading: **dev** = the 5 live-test emails + the others whose id
  hash is 0 mod 4 (11 emails); **held-out** = the other 19. Changes are chosen on dev only; the
  held-out set is read at the end.
- Per variant, 3 readings per email. For `conf-v5` the stored reading of 27 Nov is reading 1.
- Raw answers are recorded, so later code (grounding, merge, check) is replayed on the same
  answers without new calls.
- Metrics:
  - **stability**: share of field slots (document header fields and line fields, lines paired by
    position) with the same value in all 3 readings; and share of emails whose verdicts are the
    same in all 3;
  - **grounding rate**: grounded values / returned values (new rule), by level;
  - **fill rate**: lines with quantity, unit price and date read (flag ok), documents with an
    order chosen;
  - **verdicts**: matched / mismatch / to_check / not compared, and the count of `matched` with
    a key field unknown (must be 0);
  - **agreement with the text layer**: row-local check (`s02_delay_event/confirmation_verify`):
    share of quantities, prices and dates found in the text block of their own row; and Innova
    codes of the text covered by a line.
- Targets: stability ≥ 95 % of fields, grounding ≥ 98 % of returned values with the rest flagged,
  0 `matched` with a key field unknown or ungrounded. Stop when reached or when changes stop
  helping, and say where it plateaus.

### Budget and rules
Haiku only, through the provider and the consent guard; hard cap 250 calls, every call logged
(raised to 500 during the work by the coordinating agent when the set was widened; the user had
not named a number); no prompt change beyond (d); tests use the fake extractor only.

## 3. Results (28 Nov 2026)

### What was built
| Plan | Done | Where |
|---|---|---|
| a. temperature 0 | **Refused by the API**: `claude-haiku-5-5` answers 400 `invalid_request_error` to `temperature: 0` on the PDF call (document block + forced tool), and the SDK (2.9) has no such argument any more. No sampling lever exists; `effort` left unchanged | one probe call |
| b. grounding | `PdfIndex`; line values and header checked; an ungrounded number or date is flagged and not used, the document is still compared; an ungrounded order reference is never chosen; counts per document | `steps/confirmations/grounding.py`, `read.py` |
| c. verdict safety | verdict `to_check`; `matched` needs quantity, price and date of every paired line compared; `CHECK_VERSION` `check-v2`; UI reason text | `steps/s03_po_line/confirmation_check.py`, `confirmation_bridge.py` |
| d. layout help | text layer sent page by page with the PDFs; prompt `conf-v6` (copy from the text layer; a repeated header is one document); same-number documents merged in code; a text layer not in reading order counts as no text (`scrambled`) | `prompt.py`, `read.py` |
| e. two readings | `consensus.agree`, `read_twice` (second view: text layer only); measured; **not switched on** | `steps/confirmations/consensus.py` |
| f. bigger model | not built, not called: a decision for the team (section 5) | - |
| g. evaluation | below | eval folder on the data machine (outside the repo) |

### Evaluation sets
- **First set**: the 30 emails of the 27 Nov run (43 PDFs, all with a text layer). About half of
  them carry no supplier confirmation at all (Innova's own orders, delivery notes, invoices):
  per reading 15 confirmation documents with 24 lines. Dev 11 emails, held-out 19.
- **Mailbox sample** (added on the user's request): one read-only pass over the 2024-2025 mbox
  with the listener's triage rules, no LLM. 35,827 messages. Rule kinds: confirmation 1,285
  (2024) + 1,972 (2025); delay 134 + 126. With own PDFs the reader would send: confirmation
  1,167 + 1,675 emails (1,334 + 1,900 PDFs); delay 26 + 40 emails (34 + 49 PDFs), of which
  delay-and-confirmation 15 + 32. **PDFs without a text layer: 8 of 3,317** (0.2 %).
  60 emails sampled (80 PDFs), not in the first set: 36 confirmation, 12 delay-and-confirmation,
  12 delay (the mailbox has only 19 delay-only emails with a PDF), half per year where the
  mailbox allows, at most 3 per sender (32 senders), 5 emails with a scanned PDF. The sender
  domain is the same for 94 % of the candidates in this export, so the cap is per hashed sender
  address. 1 in 5 is dev (15), **45 are held-out**; no change was made after reading them.
  Per reading: 47 confirmation documents with 169 lines.

### Iterations (3 readings per email; stability = field slots equal in all 3)

| # | Change | Set | Stability | Emails with the same verdicts | Grounding | Fill qty / price / date | Verdicts over 3 readings (matched / mismatch / to check) | `matched` with a key field unknown | Calls |
|---|---|---|---|---|---|---|---|---|---|
| 0 | baseline: `conf-v5`, code of `dev` | dev 11 | 94.8 % (163/172) | 8/11 | not measured by the old code | 88 / 64 / 64 % | 7 / 8 / 13 | **4 of 7** | 62 + 2 probe + 4 retries (both sets) |
| 0 | same | held-out 19 | 95.3 % (183/192) | 17/19 | - | 100 / 82 / 69 % | 0 / 6 / 12 | 0 | |
| 1 | code only on the same answers: grounding (b), verdict (c), merge | dev 11 | 97.6 % (164/168) | 9/11 | 93.2 % (587/630) | 88 / 64 / 64 % | 3 / 8 / 16 | **0** | 0 |
| 2 | + text layer in the prompt, `conf-v6` (d) | dev 11 | 99.3 % (143/144) | 11/11 | 93.4 % | 78 / 78 / 78 % | 3 / 9 / 12 | 0 | 33 |
| 3 | + scrambled text layer = no text | dev 11 | 99.3 % (143/144) | 11/11 | **98.0 %** (625/638) | 89 / 89 / 89 % | 3 / 9 / 12 | 0 | 0 |
| 4 | second reader, text only (e) | dev 11 | 98.5 % alone | 11/11 alone | 97.1 % | 100 / 79 / 88 % | 3 / 9 / 12 | 0 | 33 |
| final | iteration 3 | first held-out 19 | **97.4 %** (187/192) | 18/19 | **99.3 %** (1175/1183) | 100 / 82 / 69 % | 0 / 9 / 9 | **0** | 71 (14 retries) |
| final | iteration 3 | mailbox dev 15 | 94.7 % (443/468) | 12/15 | 100 % (764/764) | 91 / 72 / 82 % | 1 / 19 / 16 | 0 | 191 for the 60 |
| final | iteration 3 | **mailbox held-out 45** | **95.9 %** (1487/1550) | 40/45 | **99.5 %** (3626/3646) | 94 / 90 / 98 % | 15 / 45 / 45 | **0** | |

Reading the table:
- "to check" joins the documents not compared (order number unclear or ambiguous, no text) and
  the new `to_check` verdict. Documents that are not confirmations are left out.
- Iteration 1 uses the stored answers, so the 4 wrong `matched` of the baseline are the same
  readings, now `to_check`.
- Fill on dev drops from iteration 1 to 2 because `conf-v6` classes one document as an invoice
  that `conf-v5` called a confirmation (the text layer names an invoice and no confirmation).
- The mailbox held-out by kind: confirmation emails 98.8 % stable (27 emails), delay-and-
  confirmation 88.8 % (9 emails), delay 90.6 % (9 emails, 32 slots: almost no confirmation in
  them). No `conf-v5` baseline was read on the mailbox sample (calls kept for the final numbers).
- Targets: stability ≥ 95 % reached on both held-out sets (97.4 %, 95.9 %), not on the 15
  mailbox dev emails (94.7 %); grounding ≥ 98 % reached (99.3 %, 99.5 %), every ungrounded value
  flagged and unused; zero `matched` with a key field unknown or ungrounded on every set.

### Two readings: is it worth it?
| Second reading | Set | Verdicts single → with two readings | Stability | Cost |
|---|---|---|---|---|
| same call again | dev 11 | unchanged (no value differs in 24 document pairs) | 99.3 → 99.3 % | 2 × calls |
| same call again | first held-out 19 | mismatch 9 → 7, to check 9 → 11 | 97.4 → 97.4 % | 2 × |
| same call again | mailbox held-out 45 | mismatch 45 → 38, to check 45 → 52, matched 15 → 15 | 95.9 → 96.0 % | 2 × |
| text layer only | dev 11 | unchanged; 8 values on 3 lines flagged | 99.3 → 98.6 % | 2 × calls, fewer tokens |
| text layer only | first held-out 19 (1 reading) | mismatch 3 → 0, to check 3 → 6 | - | |

A second reading never produced a `matched` or a mismatch the first did not have: it only moves
documents to "to check". Reading the same call twice takes out part of the unstable mismatches
(a wrong item or a missing line seen in one reading only), at twice the cost. The text-only
reader disagrees more because it reads worse (no layout), so its disagreement says little about
the first reading. **Not switched on**; the code is there (`read_twice`) if the team prefers
fewer unstable mismatches to cost.

## 4. Where it plateaus, and why
What still differs between readings on the mailbox sample (15 of 60 emails have at least one
field that differs; 8 of 60 a verdict that differs):
- **Which code is the item**: the same code is returned once as Innova's item and once as the
  supplier's, or with / without a drawing suffix (7 emails). The pairing with the order then
  changes (a "wrong item" in one reading only).
- **How many lines**: tables inside delay notices and multi-delivery tables are read with a
  different number of lines (2 emails; they carry most of the unstable slots).
- **A value read in one reading and left empty in another** (unit price, quantity, order reference: 4
  emails). Safe: the verdict is then `to_check`, never `matched`.
- Documents typed differently between readings when they are not confirmations (2 emails): no
  effect on a verdict.
No setting makes the model deterministic (a). The remaining levers are a second reading (above)
or a stronger reader (section 5).

What the text layer cannot prove:
- 1 PDF of the first 43 has a text layer that is not in reading order (mirrored characters):
  treated as a scan, `no_text`, to check. Scans are 0.2 % of the mailbox's PDFs.
- 1 document's order number is read by the model on every reading but is not in the text layer
  (most likely printed as an image): it is no longer used, the document is to check.

Most "to check" documents are not reading problems: the order number is not labelled as the
customer's, or the number exists in several years or series (`po_ref_unclear`, `po_ambiguous`).

## 5. For the team to decide
1. **A bigger model for the documents still to check** (plan f): not called, not built. It would
   address the plateau causes above (item code, line count). Needs a decision on cost and on the
   providers the NDA names.
2. **Two readings** (`read_twice`): twice the calls for fewer unstable mismatches; off today.
3. **Strictness of `to_check`**: a confirmation with no price, or a PO line with no date, is now
   "to check" and no longer "matched". On the mailbox held-out set 6 of 66 compared documents
   are in that state.
4. **The reader is still not called for delay emails** unless the rules also see a confirmation
   (`delay_and_confirmation`): their tables are the least stable (88.8 %).

Calls used: 416 Haiku calls (cap 500), all logged with counts only.
