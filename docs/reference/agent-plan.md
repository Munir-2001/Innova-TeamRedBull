# Agent layer plan (approved with changes, 30 Oct 2026)

**Status: approved** with the answers in `docs/silver/2026-10-30/AGENT_PLAN_ANSWERS_2026-10-30.md`. They are summarised here and win over anything below. **Start with Phase 0.**

1. **Reference engine = the code, not the note.** Port `pipeline/build_supply_demand_links.py` and `pipeline/build_impact_v0.py` (in `docs/silver/2026-10-30/pipeline/`), plus handoff 30 Oct §2–3. Phase 0 parity = the same outputs as these scripts on the 816 real events, checked on silver.
2. **CLAUDE.md is updated** to the 30 Oct version:
   - need date = production `d_original` − 1
   - actions + urgency H/M/L
   - Phase 0 margin = reference slack, with **no T terms**; the T terms come after parity as a separate step
3. **ContractData only.** `RealPathsData` is dropped. Silver exports its real data in the contract format on silver; real data never comes to this laptop.
4. **T terms** are computed on silver and shipped as a small contract table. Add its shape to the contract and a synthetic version to the generator; the app only reads it.
5. **Assistant chat is in scope, not a stretch goal.** The rule-based "why / what if / which customers" panel and the LLM loop (max 6 tool calls, number validator, fallback) are built in the week of 23–28 Nov with the dashboard. If time runs short, cut the LLM loop, never the panel.
6. **Replay:** Cyberplan pegging dated before the email is preferred over as-built links (no hindsight).
7. **New tool `run_daily_triage(as_of)`** runs the fixed pipeline, so the assistant can start the day itself. Inside it the steps stay fixed code.

## Sources and gaps

**Sources:**
- `CLAUDE.md`
- `docs/reference/data-contract.md`
- `previous-materials/docs-archive/impact-engine-plan.md`
- the "Supplier Delay Agent — Pipeline, Scope & Milestones" note (30 Oct), read from the Downloads folder and not copied into the repo because it names real orders and accounts

**Received 30 Oct:** `docs/reference/handoff-2026-10-30.md` and the silver package (`docs/silver/2026-10-30/`). §2 of this plan below was written from the note; **CLAUDE.md "The chain" now holds the authoritative steps from the reference code.**

**No LLM on this laptop.** The machine has no LLM and runs none. Everything here is plain code:
- tools
- the deterministic pipeline
- the adapters
- a chat loop that talks to Ollama through an interface

Tests use a scripted fake model. The only real-model check (qwen2.5:14b tool calling) runs on the silver Mac when its GPU is free, never at the same time as its long jobs.

## 1. Architecture

```
                 ┌──────────── system/agent/src/innova_agent/ ─────────────┐
 contract pkg    │  data/        ChainData (Protocol)                         │
 (DATA_DIR) ───▶ │               ├─ ContractData   (Parquet package, both)    │
                 │               └─ RealPathsData  (silver DuckDB/Parquet)    │
                 │  reference/   ported engine, pure functions, as_of-aware   │
                 │               arrival · demand · cover · production ·      │
                 │               customer margin · urgency · proposal         │
                 │  tools/       typed wrappers over data/ + reference/       │
                 │  pipeline/    triage (emails → events) · impact (fixed     │
                 │               order) · ranking → impact_events/links       │
                 │  assistant/   chat loop: LLM picks tools, numbers only     │
                 │               from tool results; rule-based fallback       │
                 └────────────────────────────────────────────────────────────┘
                         │ FastAPI /ui/events, /ui/events/{id}, /assistant
                         ▼
                  system/web: Today (event cards) · event detail · chat panel
```

**Data access.** The `ChainData` protocol is the only way into the data: one method per question (see the tool specs). It has two implementations, chosen by the `DATA_ADAPTER` setting:
- `ContractData` (`contract`): reads `$DATA_DIR/contract/` through `contract.reader.open_contract`. It serves the synthetic data here, and the real data too if silver exports the package (preferred: one code path).
- `RealPathsData` (`real_paths`): reads silver's native files (`innova_analytics.duckdb`, `model/delay_events.duckdb`, `*_clean.parquet`) from paths in a git-ignored `.env.local`.

Both normalise codes with `upper(trim())`, and both are opened read-only. The same tests run against both, through a shared contract test suite. On this laptop the real adapter is tested against a synthetic folder laid out like silver's.

**Triage and impact are fixed code, not agent decisions.** They are deterministic pipelines that call the same tool functions in a fixed order. The LLM appears there only where it already does: extraction (on silver) and draft wording behind the provider, with the facts check. LLM-driven tool choice exists only in the assistant chat.

**Plain Python loop, not LangGraph.** The reasons:
- There are nine tools, and two of the three flows are fixed sequences. A graph framework adds nothing there.
- The chat is one bounded loop: tool call → result → answer.
- No new dependency tree, so the code stays offline and auditable on both machines.
- A plain loop is easy to test step by step with a scripted fake model. Every step is a typed record we log.
- We can move to LangGraph later without changing the tools.

## 2. Phase 0: port the reference engine first

> **31 Oct:** the step table below came from the 30 Oct note and is superseded. The reference is the **code** (`build_supply_demand_links.py`, `build_impact_v0.py`), summarised in CLAUDE.md "The chain"; the technical plan is `docs/reference/phase0-plan.md`. In Phase 0: no T terms (margin = the reference slack), proposal values `accept / ask_partial / chase_and_reconfirm_customers / chase`.

The reference engine is ported and passes its table-driven tests before any tool or agent code is written.

**Steps** (per the 30 Oct note; the reference engine §3 in the missing handoff may change details):

| # | Function | Rule |
|---|---|---|
| 4 | `expected_arrival(event, mode)` | `announced`: new date (a ship date + transit days). `with_slip`: announced + the supplier's p80 slip, from slips known before the email date. Delay = new − `d_original` (never `d_due`) |
| 5 | `cover(item, need_dates, as_of)` | other open PO lines for the item arriving before each need date. Stock = 0 (worst case, flagged) until a snapshot exists |
| 6 | `demand(item, as_of, new_arrival)` | production orders open on the email day needing the item before the new date. As-built levels 1–4 + BOM where-used (phantom exploded). **Need date = production order `d_original` − 1 day** |
| 7 | `customer_margin(...)` | customer lines via Cyberplan pegging first, as-built link second. Margin = D_confirmed − (D_new_arrival + T_arrival→production end + T_production end→shipment). The T terms are per product family from history. Customer due = customer original date |
| 8 | `supplier_score(supplier, as_of)` | late share, mean delay and slip history, known before as_of |
| 9 | `urgency` + `proposal` | **High:** margin < 0 on ≥ 1 customer line and no other open order covers it → `chase_reconfirm`. **Medium:** a production order is hit but all margins ≥ 0, or the supplier score is poor → `chase`, or `ask_partial` when part of the qty covers the first needs. **Low:** covered or no demand before the new date → `accept`. One-line reason |

**These conflict with CLAUDE.md, which was written from the 29 Oct plan:**

| Topic | 30 Oct note | CLAUDE.md |
|---|---|---|
| Need date | production order `d_original` − 1 day | earliest component `d_needed` |
| Slack | margin formula with two T terms | due − (completion + ship days) |
| Proposal set | accept / ask_partial / chase / chase_reconfirm, plus a High/Medium/Low level | four actions without levels |

CLAUDE.md will be updated to the 30 Oct version once you confirm.

**Tests:**
- One table-driven case per rule, using the named synthetic cases already in the generator:
  - fan-out, stock covered / short / unknown, partial split
  - ship vs arrival, forwarder ETA, order-level event, two POs for one item
  - shared / phantom BOM, BOM version, unit mismatch, BOM-only customer line
- Invariants on every run:
  - short qty ≥ 0
  - allocated ≤ available
  - margin recomputes from its parts
  - nothing after as_of is read
- Parity: silver runs the ported code on the 816 real events and compares with its reference output (event counts per step, TP/FP/FN/TN). This is the acceptance gate for Phase 0.

**Effort:** 6–8 working days. That covers the reference engine port (4–5), generator additions for the T terms, supplier score history and pegging-first cases (1), and parity tooling for silver (1–2).

## 3. Tools (typed, read-only except draft and log; unit-tested)

Each tool is a function `(ChainData, Input) -> Output`. Inputs and outputs are Pydantic models, and every output carries `as_of` and `sources` (tables read). The same functions are used by the pipeline and the chat.

| Tool | Input | Output |
|---|---|---|
| `read_email` | `email_id` | event fields from `delay_events` (no body text; the body stays on silver) |
| `find_po_line` | `email_id` or (order no., item) + `as_of` | candidate PO lines, each with `match_level`, `match_confidence`, open qty |
| `supplier_history` | `supplier`, `as_of` | late share, mean delay, p80 slip, n events (known before as_of) |
| `expected_arrival` | `po_line`, `event`, `mode: announced \| with_slip` | arrival date(s), delay days, split parts, `estimated: bool` |
| `stock_and_supply` | `item`, `as_of`, `until` | stock (or `unknown`), other open PO lines with dates and qty |
| `impact` | `po_line`, `arrival`, `as_of` | production orders hit (need date, short qty), customer lines (due, margin), source as_built/bom/mrp |
| `propose_action` | impact + supply + supplier score | `action` ∈ accept/ask_partial/chase/chase_reconfirm, `urgency` H/M/L, `reason` (one line), `partial_qty`, `partial_date` |
| `draft_supplier_email` | proposal + PO facts + language | subject and body **draft only**. Template, then provider wording, then the facts check (existing `drafting.compose`) |
| `log_decision` | event id, proposal, planner action, reason | audit row (append-only). Never sends anything |
| `run_daily_triage` | `as_of` | runs the fixed pipeline (triage + impact) for the day; returns the ranked event ids. The steps inside stay fixed code |

**What the tools may not do:**
- write to ERP or Cyberplan
- change any date
- send email

The planner's click is the only send, and in v1 a send is an `.eml` export.

## 4. Flows

**(1) Triage, daily, deterministic.** The new delay events for `as_of` come in, then for each one:
1. `read_email`
2. `find_po_line`
3. events with no line or low confidence are listed for manual linking

The output is the event list.

**(2) Impact, per event, a fixed order:**
1. `expected_arrival`
2. `stock_and_supply`
3. `impact`
4. `supplier_history`
5. `propose_action`
6. `draft_supplier_email` (only when the action needs one and the link confidence is high)

Events are ranked by urgency, then margin, then priority. The output goes to `impact_events` and `impact_links`, which are the only tables the UI reads for impact.

**(3) Assistant chat, LLM-chosen tools.** A planner asks "why is this High?" or "what if half arrives Friday?":
- The loop sends the question, the tool schemas and the event context to the model, and runs at most **6 tool calls**.
- **Every number** in the answer must come from a tool result. A validator checks every number-bearing token of the answer against the tool outputs, like the existing facts check. If one doesn't match, the answer is replaced by the rule-based fallback.
- The answer **lists the tools it called** (name and inputs).
- **"What if" questions** go to the same tools with changed inputs (for example `expected_arrival` with a split). They are never computed by the model.
- **Fallback (rule-based)** when the model fails: wrong tool, malformed JSON, timeout, validator fail or step limit.
  - A keyword router maps the question to a fixed tool sequence: "why"/"perché" → propose_action trace, "what if"/"se" → expected_arrival + impact + propose_action, "who/which customers" → impact.
  - A template renders the answer from the tool outputs.

**Model check before choosing qwen2.5:14b.** On the silver Mac, when its GPU is free, run 5 sample questions with expected tool calls (scripted in `system/evals/assistant_tools.jsonl`) and record the tool choice and the JSON validity. Keep qwen if it gets ≥ 4/5 right with valid JSON. Otherwise go rule-based only for the final and keep the model for wording.

## 5. Guardrails

- Tools are read-only, plus draft and log. There is no tool that sends or writes ERP data.
- Step limit: chat 6 tool calls; pipeline fixed.
- Timeout: 30 s per model call. After it, the deterministic fallback answers.
- Every run writes a trace (tool, inputs, output hash, duration) to the audit log. No email text or names go into logs.
- A low-confidence link gets no draft, only a "link by hand" prompt.
- `as_of` is passed to every tool. The adapters refuse reads after it.

## 6. File layout

```
system/agent/src/innova_agent/
  data/__init__.py, base.py (ChainData protocol), contract_data.py, real_paths.py
  reference/arrival.py, demand.py, cover.py, margin.py, supplier.py, proposal.py, run.py
  tools/models.py (Pydantic I/O), registry.py (name -> fn + JSON schema), *.py
  pipeline/triage.py, impact.py, ranking.py, store.py (impact_events/links)
  assistant/loop.py, llm.py (Ollama /api/chat with tools; Fake), validate.py, fallback.py, prompts.py
system/agent/tests/
  test_reference_*.py (table-driven), test_tools_*.py, test_pipeline.py,
  test_assistant_loop.py (scripted fake model), test_adapters_contract.py
system/evals/assistant_tools.jsonl, system/evals/delay_cases.jsonl (20 synthetic cases)
```

## 7. Prompts (assistant only)

**System prompt:**

> You help an Innova buyer understand one supplier delay. Use only the tools. Every number you write must come from a tool result. Answer in the planner's language (Italian or English) in at most 5 sentences, then list the tools you used. If a tool cannot answer, say so. Never promise to send or change anything.

**Context message:** event id, as_of, PO line, current proposal (no email text).

**Tool schemas** are generated from the Pydantic models.

## 8. Tests

- **20 synthetic delay cases** (`system/evals/delay_cases.jsonl`). The 15 named cases from the generator plus 5 new ones:
  - a no-demand case
  - a High case with no cover
  - a Medium case with a poor supplier score
  - ask_partial
  - a low-confidence link

  Each case records the expected tool sequence (pipeline), action, urgency, margins and the short qty.
- **Pipeline:** calls the tools in the fixed order and reproduces the reference engine's numbers exactly.
- **Assistant, with a scripted fake model:**
  - right tool → the numbers equal the tool output
  - wrong tool or malformed JSON or step limit → fallback, with the same numbers
  - a number not in any tool output → rejected
- **Adapters:** one shared test suite runs on `ContractData` and on `RealPathsData` over a synthetic silver-layout folder.
- `make test` stays green. Real-model checks are marked "run on silver".

## 9. Effort against the calendar (today 30 Oct, freeze 4 Dec)

| Week | Work | Days |
|---|---|---|
| 2–7 Nov | Repo hygiene (gaps 1–2), then Phase 0: reference engine port + tests | 5 |
| 9–14 Nov | Phase 0 parity with silver; `data/` adapters; tools + tests | 5 |
| 16–21 Nov | Pipeline triage + impact → impact tables; API; 20 cases | 5 |
| 23–28 Nov | Dashboard: Today event list + detail + accept/edit/reject + decision log | 5 |
| 30 Nov–4 Dec | Real-data replay on silver; fixes; freeze | 4 |
| stretch | Assistant chat: loop, fallback, validator, panel (3–4 days) | — |

**What fits:** Phase 0, the adapters, the tools, both deterministic pipelines and the dashboard.

**What I would cut first:**
1. The LLM chat. Ship the rule-based "why is this High?" panel from the same tools: it covers the main question.
2. `RealPathsData`, if silver exports the contract package.
3. Role rename and per-planner routing (one shared queue, as the note's fallback says).
4. Gmail.

## 10. Open questions

> **Answered 30–31 Oct** (`docs/silver/2026-10-30/AGENT_PLAN_ANSWERS_2026-10-30.md`, `docs/silver/2026-10-31/PROMPT_2026-10-31.md`): 1 = the reference is the code; 2 = yes, CLAUDE.md updated; 3 = silver exports the full contract package, `RealPathsData` is dropped; 4 = silver ships the T terms as a table; 5 = the assistant is not stretch: rule-based panel + LLM loop in 23–28 Nov, cut the loop first. **New (31 Oct):** the supplier risk model becomes a second input next to email delays (`risk_scores` table; predicted-late lines through the same chain; Today = one list marked announced / predicted), planned for 16–21 Nov after parity.

1. Please copy `docs/reference/handoff-2026-10-30.md` (silver `share/for_black_laptop_2026-10-30`). Does its §3 change anything in Phase 0?
2. Need date, margin formula and urgency levels follow the 30 Oct note, not the 29 Oct plan. OK to update CLAUDE.md?
3. Will silver export the contract package (so `ContractData` covers real data), or must `RealPathsData` read its native files?
4. T terms (arrival → production end, production end → shipment): silver exports them per product family, or the app computes them from history?
5. Keep the LLM chat as a stretch goal, behind the rule-based panel?
