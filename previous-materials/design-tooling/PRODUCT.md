# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Material planners at Innova, an Italian HVAC / heat-pump manufacturer (roles: planner, controller, admin). Each morning, at an office desk on a 24–27" monitor in a lit office, a planner spends about ten minutes deciding which supplier follow-ups to approve, who to chase and which purchase-order lines are in danger. Through the day they dip back in to answer suppliers and check single PO lines.

## Product Purpose
The tool tracks every open purchase-order line against its MRP need date. It reads supplier emails, drafts reminders and expedite requests when a supplier is late or silent, and shows one place for what is pending (to approve, waiting on supplier, waiting on us) and what is at risk. Success means a planner knows the day's work within about ten seconds of opening it and never retypes confirmation data by hand.

## Positioning
It is a follow-up desk built on Innova's own ERP history, email threads and late-risk model. It never edits MRP dates: supplier promises live in their own history with source and date. Every screen can be replayed "as of" any past date, using only facts known by then.

## Operating Context
- A morning triage ritual: approve or reject drafted follow-ups, then scan the at-risk lines.
- Supplier communication is Italian and English email.
- Deadlines are counted in Italian working days.
- The product language includes:
  - PO line (`a/s/n/r`, shown as `25/00398·10`)
  - supplier account
  - item code
  - need date and supplier promise
  - state, trigger, draft, approval
- Runs fully on-prem or on a laptop, with a local LLM (Ollama).

## Capabilities and Constraints
- **Screens:**
  - Today
  - Orders at risk, with a detail sheet per PO line
  - Follow-ups (to approve, sent), with a composer
  - Inbox (waiting on us)
  - Suppliers (scorecard and supplier page)
  - Settings
  - Command palette and global search
  - `/dev/ui` component gallery
- **Hard constraints:**
  - Every view accepts an `as_of` replay date.
  - No email is sent without human approval.
  - All actions go to an append-only audit log.
  - No cloud services, external APIs or telemetry. This includes no hosted fonts or CDNs at runtime.
  - Supplier and people's names appear only in the app, never in logs, fixtures or screenshots of real data.
- **Working rules kept from `docs/ui-design-brief.md`:**
  - Tables are the product.
  - Colour carries meaning only (state: on time, at risk, late, waiting).
  - Keyboard-first: `j/k`, Enter, `a`/`r`, `/`, `g`-chords and ⌘K.
  - Every date is shown relative and absolute, in working days.
  - Nothing jumps: skeletons with the final layout, and optimistic actions with an undo toast.
  - Detail opens in a right-side sheet so the list stays visible.
  - Light and dark themes.
  - Main widths are 1280–1440px, usable at 1024px.
- **Visual direction (decided 27 Oct 2026):** standard, premium shadcn/ui in the style of Vercel and shadcn's dashboard blocks. Geist fonts, neutral palette, black/white primary. The user explicitly rejected bespoke themed visual worlds.
- **Not built yet:** the Italian UI toggle (English first). There is no planner field in the ERP export.

## Brand Commitments
- No Innova corporate brand assets are used. The app identifies as "Innova · Supplier follow-up".
- Standing preference: the category standard, executed impeccably, meaning shadcn/ui as shipped by Vercel. References: the shadcn dashboard blocks and the Vercel dashboard. Neutral (black/white) primary; colour only for state.

## Evidence on Hand
- Synthetic fixtures only (`services/agent/var/synthetic`, `apps/web/src/lib/fixtures.ts`). Real data stays outside the repo in `DATA_DIR`.
- No customer quotes, metrics or screenshots of real data may be fabricated or committed.

## Product Principles
1. Answer the screen's one question at the top, then give detail below.
2. Decisions are deterministic and explainable. Show the facts a draft or risk score came from, so planners see nothing was invented.
3. Respect the planner's morning: speed, density and keyboard reach beat decoration.
4. History is honest: replay shows only what was known then, and MRP dates are never rewritten.

## Accessibility & Inclusion
- WCAG AA contrast in both themes.
- Visible focus rings.
- Every action reachable by keyboard.
- Respect `prefers-reduced-motion`.
- Lighthouse a11y ≥ 95.
