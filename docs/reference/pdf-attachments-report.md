# PDF attachments of supplier emails (12 Nov 2026)

Why the nightly extraction now reads PDF attachments, how, and what was measured. Aggregates from the real mailbox only: no email text, no names.

## 1. Why

- **Supplier order confirmations put the confirmed date per line in the PDF, not in the email body.** It is in the PDF 78% of the time and in the body 1% (100 confirmation / email pairs, pattern matches; 25 dates checked by hand, 24 correct).
- **61% of incoming emails with a PDF have no PO number and no date in the body:** "in allegato la conferma d'ordine".
- **The body-only extraction (silver's v3) missed the delays.** On 3,333 confirmation lines linked to a PO, 20% are confirmed more than 3 days after `d_original`. About 360 emails carry such a line, and only 7 of them reached `delay_events` (428 emails in total).

## 2. What is attached

Mailbox: 35,827 emails (Jan 2024 – Dec 2025); about 14,750 PDF attachments.

| Direction | PDFs | Main types (keywords, approximate) |
|---|---|---|
| Supplier / forwarder → Innova | 6,148 | order confirmation ~2,400 · delivery note ~1,500 · unclassified ~770 · our PO sent back ~560 · shipping ~300 · quote ~260 · invoice ~150 · drawing ~150 |
| Innova → supplier | ~7,900 | our purchase order ~5,300 · unclassified ~850 · drawing ~750 · other ~1,000 |

## 3. Reading: text layer, not OCR

| | Text layer (PyMuPDF) | OCR (PaddleOCR, CPU) |
|---|---|---|
| PDFs with usable text | 14,745 of 14,748 | all |
| Accuracy | exact | dates 104/105, item codes 165/166, order refs 66/66 (40 PDFs) |
| Speed | ~6 ms per page | ~103 s per page |

The text layer is exact and about 18,000× faster. PDFs without usable text are marked `unreadable`; there is no OCR step yet. These numbers were measured with PyMuPDF; the nightly now reads the text layer with **pdfplumber** (§8).

## 4. Filtering: only the number of pages

**The only filter in use is the number of pages:** a PDF with more than `extract.pdf_max_pages` pages (default **60**) is not read. Every other PDF is read, whatever its type.

- The largest relevant incoming PDF has 56 pages, so on the real mailbox this limit drops **no** incoming PDF. It only stops catalogues; the largest PDF in the mailbox has 182 pages.
- A 10-page limit was rejected: 2 relevant PDFs exceed it.
- **No filter on document type, ERP links or a classifier.** These were tested: keyword rules, rules with ERP / email links, TF-IDF classifiers. They were not adopted, because their "relevant" label was rule-derived, not hand-checked, so no drop could be shown to be safe.

## 5. Cleaning (keeps every line with order data)

A line with an Innova item code, a date, a quantity or a PO reference is **never** removed. The cleaning removes:
- terms-and-conditions pages that hold no item or PO reference;
- page headers repeated on several pages (kept once);
- legal, bank, privacy, CONAI, sanctions and contact lines;
- empty lines and runs of spaces.

On the 6,148 incoming PDFs:

| Read | Text kept | Lost by cleaning |
|---|---|---|
| 6,122 ok, 26 unreadable, 0 over the page limit | 31% of the characters (median 1.4k per PDF) | item codes 0 · PO refs 0 · dates 0.33% · quantities 0.06% (all on terms pages) |

## 6. How it enters the nightly process

- **Step 01** (`steps/s01_email_in/attachments.py`, called from `mailbox.parse_message`):
  - reads every PDF part page by page from the text layer, with or without a `Content-Disposition` header (56 more incoming PDFs, 41 of them with our item codes) and inside attached emails;
  - applies the page limit;
  - cleans the text.
- **Step 02** (`extract.py`) reads the mailbox **twice**: first without PDFs, to select the emails to read; then the PDFs of those emails and of the (up to 2) earlier messages in their threads only.
- **Prompt v3pdf** (`llm_v3.py`):
  - the v3 schema is unchanged;
  - only with `extract.read_pdfs: true` (off until the pilot is scored); `num_ctx` 16,384;
  - each of the email's PDFs follows the body as `--- Attachment N ---`, most relevant first, at most 12k characters each and 24k per email, shared fairly;
  - PDFs of a forwarded email follow, marked as context;
  - each earlier thread message shows up to 2 of its PDFs (1.5k characters each, e.g. our purchase order) as **context**;
  - the system prompt gains one paragraph on reading attachments.
- **Check:** `clean_line` confirms dates and quantities against the body and **the email's own PDFs** (`explicit_pdf` when the date is only in a PDF), never against the thread context or a forwarded PDF. An old date in an earlier PDF can't pass as a new promise.
- **Size on the real mailbox:**
  - 11,031 incoming emails; 4,797 have PDFs;
  - 2,143 also get context PDFs from earlier messages;
  - about 9.4M input tokens in total, ~8.5k for the largest prompt.

## 7. Open

- **No LLM run with PDFs yet:** pilot on 200 emails, Qwen 2.5 14B vs a larger model, scored on a hand-labelled set.
- **OCR** for the `unreadable` PDFs.
- **Silver's `build_delay_events.py`:** its date check must also search the PDF text.
- **Library licence: closed.** pdfplumber (MIT) replaced PyMuPDF (AGPL-3.0), see §8. To confirm on silver: the 40-PDF accuracy set and the cleaning numbers of §5 with pdfplumber.
- **Cleaning loss to re-measure:** the 0.33% above counted only the dates the old dd/mm/yyyy rule recognised; the cleaning now keeps every line with a date in the shared recogniser's forms.
- **Our own PO PDFs:** 19% of their line dates differ from `d_original`. Which date is the baseline is a question for silver.

## 8. Library choice: pdfplumber (14 Nov 2026)

PyMuPDF is AGPL-3.0 or paid. Nine permissive alternatives were compared on the laptop (synthetic data and a local sample, aggregates only). What matters for the LLM is that **a table row stays on one line**: the item code, the quantity and the date together. Nearly every library finds the values; they differ on rows.

| Library (licence) | Values found, synthetic | Rows on one line, synthetic | Rows on one line, local sample | ms / page |
|---|---|---|---|---|
| PyMuPDF, sorted (AGPL), the earlier choice | 100% | 100% | 100% | 16 |
| **pdfplumber (MIT)** | 100% | **100%** | **100%** | 49 |
| pypdf, layout mode (BSD) | 92% | 92% | 90% | 12 |
| pypdfium2 (Apache / BSD) | 100% | 85% | 37% | 3 |
| pdftext (Apache) | 100% | 85% | 37% | 21 |
| pypdf (BSD) | 100% | 22% | 44% | 19 |
| extractous / Tika (Apache) | 100% | 85% | 44% | 146 |
| pdfminer.six (MIT) | 81% | 0% | 0% | 56 |

- **Synthetic:** 48 order confirmations and delivery notes with known answers (535 table rows), from six generators and layouts: tables with wrapped descriptions, fixed columns without a grid, several pages with repeated headers, an HTML table, landscape with the date column first, letter-spaced 7 pt text.
- **Local sample:** 32 supplier PDFs, with no answer key. The reference is what at least half of the libraries found (194 item codes, 201 dates, 32 PO references). pdfplumber found all of them.
- **Why the others lose rows:**
  - pypdfium2, pdftext, pypdf and Tika follow the order the text was written into the PDF, so a wrapped description pushes the quantity and date onto later lines;
  - pdfminer.six splits letter-spaced text into single letters and found 31% of the PO references;
  - pypdf and pdfminer.six read nothing from the HTML-rendered PDF.
- **Cost:** about 3× slower than PyMuPDF. That doesn't matter for a nightly run that reads only that day's emails.
- **Dependencies:** pdfminer.six (MIT), pypdfium2 (Apache / BSD), Pillow, cryptography; PyMuPDF is gone.
- **Not tested:**
  - Poppler `pdftotext` (GPL: the same licence question);
  - ML-based parsers such as Docling and marker (too heavy for a text layer).
- **To confirm on silver:** run the comparison on the 40-PDF accuracy set, which has answers.
