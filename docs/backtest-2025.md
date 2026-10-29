# Backtest of the follow-up engine, 2025-04-01 → 2025-12-31

Replayed day by day with the rules in `config/rules.json`. Each day sees only what was known
then; outcomes (receipt dates) are used for scoring only. Aggregates only.

| Measure | Value |
|---|---|
| Working days replayed | 189 |
| Follow-ups raised | 18,027 (95.4 per working day, all planners together) |
| Escalations to planner (3rd no-reply) | 8 |
| Lines that got at least one follow-up | 5,458 |
| Lines that were later received > 7 days after need | 9,795 |
| … of which got a follow-up before receipt | 2,079 |
| **Recall** (later-late lines that got a follow-up) | **21.2%** |
| Median lead of the first follow-up before the need date (late lines) | -1 wd |
| Triggered lines received so far | 5,082 |
| … of which arrived on time (≤ 7 days after need) | 3,003 |
| **Noise** (triggered lines that ended on time) | **59.1%** |

## Follow-ups by trigger

| Trigger | Follow-ups |
|---|---|
| overdue_no_news | 11,269 |
| no_confirmation | 5,587 |
| need_date_near | 1,034 |
| no_reply | 101 |
| promise_after_need | 35 |
| high_risk_confirmed | 1 |

Per planner-day cannot be computed yet: the export has no planner field (planner_assignment
is empty). Thresholds were not tuned to improve these numbers.
