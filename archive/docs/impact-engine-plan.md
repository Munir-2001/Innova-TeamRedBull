Innova Work

**Impact engine, backtest and UI plan**

Version 1, 29 October 2026. Scope: the core chain to 15 December. No
real data in this document.

1\. Purpose and scope

The system answers one question for an Innova buyer or MRP controller:

*"A supplier announced a delay. Does it hurt anyone, whom, by how much,
and what should I do?"*

Everything we build until 15 December serves that question: the impact
engine computes the answer, the backtest proves it on 2024-2025 history,
and the UI shows it. Anything that does not serve it waits.

| **In scope now** | **Delay events from emails; impact engine (PO lines -\> production orders -\> customer lines); proposal per event; backtest; UI for the chain; risk score as input.** |
|------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| On hold (later)  | Authentication and user accounts, supplier filters per planner; Gmail connection; real-data import into the app; ERP write-back; production capacity.                 |
| Never            | Changing MRP dates; running our own MRP for live use; sending emails without human approval.                                                                          |

2\. The chain at a glance

| **Step**      | **What happens**                                                                | **Built from**                                                  | **Status**                                 |
|---------------|---------------------------------------------------------------------------------|-----------------------------------------------------------------|--------------------------------------------|
| 1 Delay event | Email -\> order, item, qty + unit, old/new date, ship or arrival, partial split | v3 LLM extraction + re-linked emails                            | v3 done; re-link and delay_events to build |
| 2 PO lines    | Which open PO lines the event changes, and their new expected arrival           | po_lines + delay event                                          | Data ready                                 |
| 3 Demand      | Which production orders and customer lines need those items, and when           | As-built component lines; BOM for orders not yet released       | As-built ready; BOM exported 29 Oct        |
| 4 Cover       | Does stock or another incoming PO cover the need before the new arrival?        | Our stock estimate (history); Innova MRP proposal (live, later) | Stock unknown until Innova sends it        |
| 5 Production  | New feasible start and completion per affected production order                 | Planned start/end + arrival of the short parts                  | To build                                   |
| 6 Customers   | Slack per customer line: due date minus expected completion                     | Customer lines (confirmed / requested date)                     | To build                                   |
| 7 Proposal    | Accept / ask partial / chase / re-confirm customer, with quantity and date      | Rules on steps 4-6 + risk score                                 | To build                                   |

3\. Impact engine

3.1 Inputs

| **Input**         | **Fields used**                                                                                                                                                           | **Source**                                    |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------|
| Delay event       | event id, date known (email date), supplier, PO line(s) or order + item, qty, unit, old date, new date, date kind, qty now / date now, qty later / date later, confidence | delay_events (silver Mac, from v3 + re-link)  |
| PO lines          | line key, supplier, item, qty, qty received, original date, current promise                                                                                               | po_lines                                      |
| Demand: as-built  | production order, component, qty required, need date, qty issued                                                                                                          | production_components (Y lines)               |
| Demand: BOM       | parent BOM, child item, qty per parent, unit, scrap, valid from / to                                                                                                      | movdis + distbas + artico (item -\> BOM code) |
| Production orders | item, qty, planned start, planned end, due date, internal / subcontracted                                                                                                 | production_orders                             |
| Customer lines    | customer, item, qty, requested date, confirmed date, due date                                                                                                             | customer_lines + production -\> customer link |
| Cover             | stock per item per day (estimate) or "unknown"; other open PO lines for the same item                                                                                     | stock_projection (later); po_lines            |
| Lead times        | measured lead time per supplier x item (p50, p80); typical ship-to-arrival days                                                                                           | supplier_item_leadtimes; history              |
| Risk              | probability the line is late; probability a revised promise slips again                                                                                                   | risk_scores (XGBoost, silver Mac)             |

3.2 Steps (deterministic code, as_of-aware)

Every step uses only data known on the as_of date: the email date in the
backtest, today in live use.

1.  **Resolve the event.** Map it to PO lines (exact line, or all open
    lines of the order for the named items). New expected arrival = new
    date if it is an arrival date; new date + typical ship-to-arrival
    days if it is a ship date. A partial split gives two arrivals: qty
    now at date now, the rest at date later.

2.  **Find the demand.** Open production-order component lines for the
    item with need date on or after as_of (as-built). For customer lines
    that have no production order yet: explode the item BOM valid on the
    customer due date, multiply qty per parent (+ scrap) by the customer
    qty, and offset the need date by the usual production lead time.
    Mark each demand with its source: as_built or bom.

3.  **Net the cover.** Available before each need date = stock
    estimate + other open PO lines for the item that arrive earlier. If
    stock is unknown, count it as zero and flag the result "stock
    unknown" (worst case).

4.  **Allocate.** Sort the demands by need date. Give the available
    quantity to the earliest needs first; the delayed quantity arrives
    at the new date. A demand is short if its need is not covered before
    its need date; short qty and days short are recorded per demand.

5.  **Production impact.** For each production order with a short
    component: new feasible start = max(planned start, latest arrival of
    its short components); new completion = new start + planned duration
    (planned end - planned start); delay days = new completion - planned
    end.

6.  **Customer impact.** For each customer line served by an affected
    production order (or a BOM demand): expected ship = new completion +
    usual completion-to-ship days; slack = due date (confirmed, else
    requested) - expected ship. Negative slack = the customer will be
    late.

7.  **KPIs per event.** Components affected, PO lines affected,
    production orders affected, customer lines affected, customers
    affected, total short qty, earliest customer due date hit, worst
    slack.

8.  **Proposal.** Rules in order: covered -\> accept new date; a partial
    quantity by the earliest need date would cover the negative-slack
    demands -\> ask partial (qty, date); slack still negative with
    partial -\> re-confirm customer date and chase; otherwise
    chase/expedite. Each proposal carries its reason in one sentence.

9.  **Priority.** Priority = risk x impact x urgency: risk from the
    model (or 1 when the supplier already announced the delay), impact
    from the KPIs (customer lines with negative slack, value), urgency
    from days to the earliest need.

3.3 Do we need a model?

The engine itself is rules, not a model: every number can be traced and
tested. Models only feed it:

| **Part**                                                                 | **Model or rule**                                           | **Why**                                                      |
|--------------------------------------------------------------------------|-------------------------------------------------------------|--------------------------------------------------------------|
| Email -\> delay event                                                    | LLM (Qwen, local), not trained                              | Reading free text; accuracy measured with 100 hand labels    |
| Expected arrival when the supplier gives only a ship date or nothing yet | Measured lead times (p50/p80); optional days-late regressor | Simple, explainable; regressor only if it beats p50          |
| Will a line be late before any email?                                    | XGBoost risk model (trained on history)                     | Ranks open lines; already built and tested as_of             |
| Will a revised promise slip again?                                       | XGBoost feature / simple rate per supplier                  | One in four revised promises slipped again in history        |
| Demand, allocation, production and customer impact, proposal             | Rules (deterministic code)                                  | Must be exact, auditable, consistent with how planners think |

3.4 Outputs

- **impact_events:** one row per delay event and as_of: KPIs, proposal,
  reason, priority, flags (stock unknown, BOM-based, low link
  confidence).

- **impact_links:** one row per event x affected demand: PO line,
  component, production order, customer line, need date, short qty, new
  start, new completion, slack, source (as_built / bom / mrp),
  confidence.

- **These two tables are the only thing the UI reads for impact.** A
  better source later (stock, MRP proposal, pegging) changes rows, not
  screens.

3.5 Rules and edge cases

- Units: convert BOM and PO units before comparing quantities; flag
  lines where no conversion exists.

- Shared BOMs: several items can use one BOM code; always go item -\>
  BOM, never BOM -\> item.

- Phantom BOMs: explode through them to their components.

- Several POs for the same item: all count as cover in arrival order;
  the delayed line moves to its new date.

- Partial deliveries already received count as cover from their receipt
  date.

- Subcontracted production orders: same logic, but flag them (their
  lateness has other causes).

- Low link confidence (email -\> PO): show the impact, but mark it and
  never draft an email without a planner check.

- Live use: when the MRP proposal is available, show it next to our
  estimate; never mix the two numbers.

3.6 How we test the engine

- Table-driven unit tests on synthetic data: the fan-out case (1
  supplier, 3 components, 4 production orders, 4 customers), stock
  covers, stock unknown, partial split, ship vs arrival date, shared
  BOM, phantom BOM, two POs for one item.

- Invariants checked on every run: short qty never negative; allocated
  qty never exceeds available; slack recomputes from its parts; as_of
  never sees later data.

- Then the same code runs on history in the backtest (section 4).

4\. Backtest

The backtest replays 2025: for each date we pretend it is that day, run
the system with only the data known then, and compare with what really
happened. It answers three questions.

4.1 Does the engine predict the right impact?

1.  For every 2025 delay event (from the v3 emails), run the engine
    as_of the email date.

2.  Compare its predicted affected production orders with what happened:
    did those orders complete late (actual completion vs planned end)?
    Did the predicted customer lines ship late (actual shipment vs
    confirmed date)?

3.  Metrics: precision (of the production orders and customer lines we
    flag, how many were really late), recall (of the really late ones
    linked to the event's items, how many we flagged), and the error in
    days of the predicted delay.

4.  Run twice: with stock "unknown" (worst case) and, when available,
    with the stock estimate. The difference shows what stock data is
    worth.

4.2 Does the system warn earlier than today?

1.  Every Monday of 2025, score all open PO lines (risk model) and apply
    the triggers (no confirmation, promise after need date, no reply,
    need date near, high risk).

2.  For each line that later arrived more than 7 days late: was it
    flagged, and how many working days before its need date was the
    first flag?

3.  Compare with the supplier's own warning date from the emails
    (historically, most suppliers warned only after the original due
    date).

4.  Report: share of late lines flagged, median working days of warning,
    and the number of flags a planner would have seen per week (the
    workload).

4.3 Are the proposals sensible?

- Partial: when the engine proposed a partial quantity, compare it with
  partial deliveries that actually happened and with the quantity the
  earliest production orders really consumed.

- Re-confirm customer: when the engine predicted negative slack, how
  often did that customer line actually ship late?

- Accept: when the engine said "covered", how often did the affected
  production orders still complete on time?

4.4 Rules for a fair backtest

- Only data known on the as_of date: emails sent before it, receipts
  before it, risk scores from the as_of model.

- Never use fields whose export holds only the final value (current due
  date, date-changed flags).

- History has no live MRP proposal and no stock yet: results are
  labelled "our estimate, stock unknown" until those arrive.

- Results are associations, not proof that chasing works: we cannot
  replay what a supplier would have done if chased.

5\. UI: every element answers a question of the chain

Rule for the UI: if an element does not show an engine output or lead to
a planner decision, it is removed. Four screens are enough for the
final.

5.1 Today (home): "what needs me now?"

| **Element**                              | **Question it answers**       | **Data**                                                        |
|------------------------------------------|-------------------------------|-----------------------------------------------------------------|
| Header sentence                          | How much is at risk today?    | count of impact_events open; customer lines with negative slack |
| Delay-event cards, sorted by priority    | Which delays hurt most?       | impact_events: supplier, KPIs, proposal, priority               |
| Proposal on each card + Approve / Change | What should I do?             | impact_events.proposal, reason                                  |
| Lines at risk without an email           | What is going wrong silently? | risk_scores top-K with reasons                                  |

5.2 Delay event detail: "who exactly is affected?"

| **Element**                    | **Question it answers**                          | **Data**                                                                                      |
|--------------------------------|--------------------------------------------------|-----------------------------------------------------------------------------------------------|
| Event summary (from the email) | What did the supplier say?                       | delay_events: old/new date, qty, partial, reason; link confidence                             |
| Impact tree                    | Which parts, orders and customers depend on it?  | impact_links: PO line -\> component -\> production order -\> customer line, with source badge |
| Slack per customer line        | Who will be late, by how many days?              | impact_links.slack                                                                            |
| Proposal + draft message       | What do I ask the supplier or tell the customer? | proposal, qty, date; template draft (human approval)                                          |

5.3 Orders at risk: "which PO lines should I watch?"

| **Element**                                    | **Question it answers**          | **Data**                                       |
|------------------------------------------------|----------------------------------|------------------------------------------------|
| Table of open PO lines                         | Which lines threaten production? | po_lines + risk_scores + impact KPIs           |
| Columns: need date, promise, gap, risk, impact | How close and how bad?           | promise vs need; risk; customer lines affected |
| Default sort: priority                         | Where do I start?                | risk x impact x urgency                        |

5.4 Customer deliveries at risk: "which customers will suffer?"

| **Element**                        | **Question it answers** | **Data**                                        |
|------------------------------------|-------------------------|-------------------------------------------------|
| Customer lines with negative slack | Whom must we warn?      | impact_links grouped by customer line           |
| Causing supplier lines             | Why is it late?         | events and PO lines linked to the customer line |

5.5 Removed or parked

- Inbox (waiting on us), supplier scorecard pages, settings beyond
  trigger thresholds, user management, Gmail views: parked until the
  chain works end to end.

- Charts that do not lead to a decision: removed.

6\. Plan to 15 December

| **Week**     | **Silver Mac (real data)**                                                     | **Black laptop (app, synthetic data)**                         |
|--------------|--------------------------------------------------------------------------------|----------------------------------------------------------------|
| 2-7 Nov      | Check v3; re-link; build delay_events; BOM checks                              | Shared CLAUDE.md; synthetic generator with fan-out; importer   |
| 9-14 Nov     | supply_demand_links (as-built + BOM); engine on real history                   | Impact engine steps 1-9 with tests; impact tables              |
| 16-21 Nov    | Backtest 4.1 and 4.2, first numbers                                            | UI: Today + event detail on engine output                      |
| 23-28 Nov    | Retrain risk model with fair email features; backtest 4.3; MRP layer if access | UI: orders at risk + customer view; proposal and draft         |
| 30 Nov-5 Dec | Freeze model; final backtest; 100 hand labels                                  | Real-data replay of the final export (local only); demo script |
| 7-12 Dec     | Numbers for the report                                                         | Polish, report, slides                                         |
| 15 Dec       | Final event                                                                    |                                                                |

7\. Dependencies on Innova

- Read access to the Cyberplan (CYBER) database, or the four CYB_EXP
  views copied into UNITN: MRP proposal history.

- SQL password for scripted exports.

- Stock per item and warehouse at 31/12/2025, and the movement reason
  codes with + or -.

- Confirmation: which field holds the supplier-confirmed date; whether
  the MRP proposal gives the required date per PO line; whether
  ar_codappr is the preferential planner.

*Without them the system still works, with stock "unknown" and our
estimate instead of the MRP; results are labelled accordingly.*
