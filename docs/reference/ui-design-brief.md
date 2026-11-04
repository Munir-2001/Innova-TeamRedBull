# UI design brief — Innova Supplier Follow-up

Goal: a calm, modern, minimalist planning tool. A planner opens it in the morning and in 10 seconds knows what to approve, who to chase and which orders are in danger. Think "quiet control room", not "BI dashboard": few colours, lots of white space, numbers that line up, state shown by form (dots, pills, stripes), never by walls of colour.

Build the UI first on synthetic data; the real import (Phase 1) plugs into the same components.

## 1. Principles
1. One question per screen, answered at the top (a sentence + 3–4 numbers), detail below.
2. Tables are the product. Make them excellent: dense but airy rows, sticky header, tabular numbers, right-aligned figures, row hover reveals actions.
3. Colour = meaning only. Neutral UI; one accent for interaction; semantic colours only for state (on time / at risk / late / waiting).
4. Every date is relative AND absolute: "in 3 wd · 12 Mar". Working days (wd) everywhere for deadlines.
5. Nothing jumps: skeleton loaders with the final layout, no layout shift, optimistic approve/reject with undo toast.
6. Keyboard first for power users: `j/k` move rows, `enter` open, `a` approve, `r` reject, `/` search, `g t` Today, `g r` at risk, `⌘K` command palette.

## 2. Design tokens (define once in Tailwind theme + CSS variables, light and dark)
- Font: **IBM Plex Sans** (UI) + **IBM Plex Mono** (codes, numbers in tables) via next/font. Type scale: 12 / 13 / 14 (base) / 16 / 20 / 28. Weights 400 / 500 / 600 only.
- Neutrals: slightly cool grey ramp (50–950), background `#FAFAFB` light / `#0E1013` dark, surface white / `#15181C`, borders 1px at 8% contrast.
- Accent: one deep blue (`~#2F5BEA` light, lighter in dark) for links, focus rings, primary buttons, selected row.
- Semantic (muted, accessible on both themes): on-time green, at-risk amber, late red, waiting slate-blue, neutral grey. Use as 8px dots, 3px left stripes on rows, or soft pills (10% tint + full-tone text). Never full-colour backgrounds.
- Radius 8px cards, 6px inputs/pills; shadows almost none (1 subtle elevation for popovers only); spacing 4px grid, page gutters 24–32px.
- Numbers: `font-variant-numeric: tabular-nums` everywhere.
- Motion: 120–180 ms ease-out, respect `prefers-reduced-motion`.
- Icons: Lucide, 16px, 1.5 stroke, only where they carry meaning.

## 3. Layout shell
- Left sidebar (collapsible to icons, 232px): logo wordmark "Innova · Follow-up", nav: Today, Orders at risk, Follow-ups (count badge), Inbox (count badge), Suppliers, Settings (admin). Bottom: user, role, theme toggle.
- Top bar: page title, global search (PO number, item, supplier), **as_of date picker** (default today). When as_of ≠ today: a slim amber band across the top "Replay · viewing 30 Jun 2025 as it looked then" with "Back to today".
- Content max-width 1440px; detail opens in a right-side sheet (60% width) so the list stays visible; full page via "Open".

## 4. Screens
**Today**
- Greeting line: "Tuesday 30 June · 12 follow-ups to approve, 7 suppliers waiting on us, 23 lines at risk this week."
- 4 KPI tiles (number + tiny 8-week sparkline + delta): To approve · Waiting on supplier · Waiting on us · At risk (next 10 wd).
- Two columns below: "Approve now" (top 5 drafts, inline approve) and "At risk this week" (top 8 lines). Then "Waiting on supplier, oldest first".

**Orders at risk**
- Filter bar as chips: horizon (5 / 10 / 20 wd), planner, supplier, group, state, risk ≥. Saved views.
- Table columns: state dot · PO line (mono, e.g. 25/06485·25) · supplier · item (mono) + description · qty · need date (rel + abs) · promise (rel + abs, struck-through old promise on hover) · gap (± wd, coloured) · risk (small bar 0–100 + top reason text) · downstream (icon + "3 prod · 2 cust") · last email (one-line summary, muted) · actions on hover (draft follow-up, snooze, open).
- Empty state: "Nothing at risk in the next 10 working days" with a small illustration-free check mark.

**PO line detail (sheet)**
- Header: PO line, supplier, item, qty; state pill; risk score with reasons list.
- Promise chart: horizontal timeline from order date to receipt — need date as a vertical line, each promise as a dot (ERP or email source), today/as_of marker; slips shown as arrows. Minimal axis, no gridlines.
- Timeline feed (merged ERP + emails): icon by type, date, one-line LLM summary, link confidence chip, expand to show the email text (only here).
- Downstream: production orders and customer lines affected, with their own due dates.
- Actions: Draft follow-up (opens composer with template), Snooze, Mark do-not-chase.

**Follow-ups**
- Two tabs: To approve · Sent. Each item a card: trigger label ("No reply for 3 wd", "Promise after need date"), PO line, supplier, draft preview (first 3 lines), language tag IT/EN. Approve / Edit / Reject. Bulk approve with checkbox.
- Composer: side-by-side — left the draft editor, right the thread context and the facts used (PO, qty, need date, last promise) so the planner sees nothing was invented.

**Inbox (waiting on us)**
- List like a mail client, but grouped by PO line: supplier question/proposal summary, age, suggested reply button.

**Suppliers**
- Table: supplier, group, open lines, at risk, late rate (bar), median reply time, confirmation lag, warning lead, revised-promise reliability. Click → supplier page with KPI tiles, small trend charts, reasons mix (horizontal bars), open lines table.

**Settings**: trigger thresholds (form with live preview "would have triggered N follow-ups last week"), do-not-chase list, calendars, users, system status (DB, Ollama, last import) as simple status rows.

## 5. Charts
Recharts, styled to the tokens: no chart borders, no gridlines except one faint baseline, labels in 12px muted, direct labels instead of legends, one accent colour + semantic colours, tooltips as small cards. Sparklines 80×24, no axes.

## 6. Components (shadcn/ui, restyled)
AppShell, Sidebar, TopBar, AsOfPicker + ReplayBanner, KpiTile (+ Sparkline), StatePill / StateDot, RiskBar, RelDate, GapBadge, DataTable (TanStack: sort, filter chips, column visibility, virtualised for 20k rows, keyboard nav), DetailSheet, TimelineFeed, PromiseChart, DraftCard, Composer, EmptyState, Skeletons, Toast with undo, CommandPalette (⌘K).

## 7. Quality bar
- WCAG AA contrast in both themes, visible focus rings, all actions keyboard-reachable.
- 1280px and 1440px are the main widths; usable at 1024px; read-only on tablet.
- Lighthouse a11y ≥ 95. Storybook (or a `/dev/ui` page) showing every component in light and dark with synthetic data.
- No personal data in screenshots or Storybook fixtures (synthetic only).
