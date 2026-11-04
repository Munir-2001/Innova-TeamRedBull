# previous-materials: kept, not used

Everything here was part of the repo before the restructure of 4 Nov 2026. It is kept for history and reference, but the running system no longer uses it.

- Nothing in this folder is built, linted, type-checked or tested. `make test`, ruff, mypy, pytest, ESLint, TypeScript, Vitest, Playwright and the Docker builds all run inside `system/` only, so this folder is outside their reach.
- Do not import from here. If something here is needed again, move it back into `system/` with its tests, in its own PR.
- The same rules as the rest of the repo apply: synthetic data only, no real names or codes.

Why the move: the team and the assessors found the repo hard to read. The running code now sits in one folder (`system/`), and the link from each piece of code to the supply-chain step it implements is in `docs/how-it-works.md`.

## What is here

| Folder | What it was | Why it was retired |
|---|---|---|
| `v1-follow-up-tracker/` | The v1 follow-up tracker of 26–27 Oct, in its original tree (`system/agent/...`, `system/web/...`). It holds the Inbox screen, the Follow-ups screen (approval queue and read-only preview), the Suppliers list and supplier page, the `/dev/ui` component gallery and the sidebar badges (`/counts`). On the agent side: the follow-up queue (`queue.py`, `api/queue.py`), the follow-up engine run (`engine/run.py`, the `innova-agent replay` command and `make replay`), the supplier scorecard (`readmodel/supplier_stats.py`), and their tests. | The owner confirmed on 4 Nov that these screens are retired. CLAUDE.md lists them as parked, and none of them shows an impact-engine output. The final screens are Today, event detail, Orders at risk, Customer deliveries, the assistant panel and Settings. |
| `v1-follow-up-tracker/system/agent/src/innova_agent/{api/ui.py, readmodel/service.py, readmodel/schemas.py, cli.py}`, `.../tests/test_ui_api.py` | Full copies of these files as they were before the trim. The trimmed versions in `system/` are still used by Orders at risk, Customer deliveries, Settings and search. | Only the parts used by the retired screens were removed from `system/`: the `/followups`, `/inbox`, `/suppliers`, `/suppliers/{account}`, `/suppliers.csv` and `/counts` endpoints and their service methods, plus the `replay` CLI command. The copies keep the removed code readable without digging through git history. |
| `docs-archive/` | Was `docs/archive/`: the handoff of 29 Oct, the first impact-engine plan, the v1 backtest report, an overnight report, an early contract draft, and three old screenshot sets (phase 0.5, a redesign, the first shadcn pass). | Superseded by `docs/reference/handoff-2026-10-30.md` and the current screens. |
| `design-tooling/` | `DESIGN.md` (the design system as built) and `PRODUCT.md` (the product brief), written for the design tool. | Both describe the v1 screens. Their still-true rules are folded into `CONTRIBUTING.md` ("UI rules"): standard shadcn/ui, neutral palette, Geist served locally, colour only for state, tables first, keyboard first, AA contrast. The tokens live in `system/web/src/app/globals.css`. |
| `impeccable/` | Was `.impeccable/`: the design tool's working files (briefs, candidate visual directions as HTML mock-ups, the chosen "canon" look). | The design direction was decided on 27 Oct and is now built. The files are history only. |
| `real-data-gates/` | `test_gate1_real_data.py` and `test_gate4_real_data.py`: phase 1 and 4 checks that open the real export outside the repo. They only ran on the silver Mac. | They never ran in `make test` (they are always skipped on a laptop). Gate 4 checks the supplier scorecard, which is now retired. |

`.claude/skills/` (the design skill) was also removed from git on the same day. It is git-ignored and stays on each machine's disk.
