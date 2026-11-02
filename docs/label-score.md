# label-score: scoring the hand-labelled email sample (#21, #4)

`innova-agent label-score` scores a hand-labelled sample of the supplier emails the local LLM
extracted. It runs **on the silver Mac** on the real sheets. On the black laptop it is built and
tested only on synthetic sheets (`services/agent/tests/fixtures_labels.py`).

**Outputs are aggregates only; the sheets never leave silver.** The report holds counts, rates
and intervals. It never contains a sample id, email id, order number, item code, note, reviewer
name or any other row value, and the command prints nothing per row.

## How silver runs it

```bash
cd services/agent
uv run innova-agent label-score \
  --dir /path/to/labelling_sheets \
  --key /path/to/labelling_key.csv \
  --out /path/outside/the/sheets/folder   # default ./label-score-out
```

- `--dir`: folder with `labelling_part1*.xlsx` … `labelling_part4*.xlsx` (glob
  `labelling_part[1-4]*.xlsx`). Each workbook: first worksheet, header in row 1.
- `--key`: `labelling_key.csv`, the read-only columns per `sample_id`.
- `--out`: gets `label_score.md` (tables) and `label_score.csv` (long format:
  `section, group, metric, value, n, ci_low, ci_high`). **An `--out` inside `--dir` is refused**
  (exit 2): the sheets folder holds real data and the outputs go elsewhere.
- The command prints only the md path and a one-line summary.

## Columns

Columns may be in any order; extra columns are ignored.

| Kind | Columns |
|---|---|
| Read-only (from the key) | `sample_id, stratum, email_id, llm_event_type, llm_v3_event_type, llm_order_numbers, llm_items, llm_new_date, llm_lines, linked_po_lines, in_delay_events` |
| Human | `H_is_delay` (Y/N/?), `H_event_type`, `H_order_number`, `H_item`, `H_new_date` (YYYY-MM-DD, or a real Excel date), `H_quantity`, `H_po_link_correct` (Y/N/no_link/?), `H_llm_correct` (Y/partly/N), `H_notes`, `reviewer` |

The key is authoritative for the read-only columns. When a sheet cell disagrees with the key
(compared as text, case-insensitive) the key value is used and the cell counts as one
**sheet-edit warning**. A sheet row whose `sample_id` is not in the key is not scored; it is
counted (`rows_not_in_key`).

## Overlap between labellers

A sample may appear in two parts. Per-field scores use the **first labeller by part number**;
if that row is completely unlabelled and a later part labelled the sample, the labelled row is
used. The first two labellers from different parts form an overlap pair for the agreement
section.

## Metrics

All rates come with n and a 95 % Wilson interval (z = 1.959964; n = 0 gives no value).

1. **Delay detection** (`delay_detection.llm_event_type`, and the same for
   `llm_v3_event_type`). Predicted positive = the LLM event type is `delay_notice`,
   `new_delivery_date` or `partial_delivery`. Truth = `H_is_delay == "Y"`. Rows with `?`,
   blank, another value, or no LLM prediction are excluded and counted
   (`excluded_unsure`, `excluded_blank`, `excluded_other`, `excluded_no_prediction`).
   TP/FP/FN/TN, precision and recall (with Wilson), F1. Overall (`all`) and per `stratum=…`.
2. **Extraction accuracy** (`extraction`), only rows with `H_is_delay == "Y"` and a human value
   that is neither blank nor `?`. An unreadable human date or quantity is counted as
   `human_unreadable` and left out.
   - event type: `llm_event_type` vs `H_event_type`, lower case, trimmed.
   - order number: `llm_order_numbers` is a list (JSON list, or split on `;`, `,`, `|`, white
     space; values with inner spaces such as `PO 900` are also tried whole). Correct when the
     human value matches any entry after: upper case, spaces removed, leading zeros of every
     digit run removed.
   - item: same list rule, upper case, trimmed.
   - new date: both sides parsed as dates (ISO, `dd/mm/yyyy`, `dd.mm.yyyy`, `yyyymmdd`, Excel
     serial or Excel date), compared as dates.
   - quantity: `llm_lines` JSON → the values under qty-like keys (`qty`, `quantity`, `qta`, …),
     or every number if there are none; plain text → every number. Correct when the human
     quantity equals any of them within 1e-6. `1.234,5`, `1,234.5` and `12,5` are read; a single
     comma is a decimal comma.
3. **PO-link accuracy** (`po_link`): Y over Y + N of `H_po_link_correct`. `no_link` is counted
   separately; `?`, blank and other values are excluded and counted. Overall and split by
   `in_delay_events`.
4. **LLM overall** (`llm_overall`): shares of `H_llm_correct` Y / partly / N over the rows with
   one of those values; others counted as `excluded`.
5. **Share of `?`** (`unsure_share`) per human column (except notes), over the labelled rows.
6. **Counts**: rows read per part, samples scored, labelled and unlabelled rows (unlabelled = all
   `H_` columns blank), samples found in more than one part, extra rows of a sample inside one
   part, sheet-edit warnings, rows not in the key, number of distinct reviewers (a number, never
   names).
7. **Agreement** on the overlap: number of overlap samples; Cohen's kappa on `H_is_delay` (Y/N
   pairs only); raw agreement per human column (pairs where both values are neither blank nor
   `?`, compared with the same normalisation as above).

Group labels are `all`, `stratum=<stratum>`, `in_delay_events=<flag>` or a field / column
name. The strata are the sampling categories of the key, not row values.

## Code

`services/agent/src/innova_agent/labels/`: `read.py` (sheets + key), `metrics.py` (pure
functions: confusion, Wilson, kappa, field compare), `score.py` (records), `report.py` (md +
csv), `cli.py`. Tests: `services/agent/tests/test_label_score.py`.
