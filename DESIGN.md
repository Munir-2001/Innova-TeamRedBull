# Design system: Innova · Supplier follow-up

This is standard shadcn/ui in the style of the Vercel dashboard. It aims for the familiar category look, built carefully. The source of truth is `apps/web/src/app/globals.css`, and WCAG AA contrast for its tokens is unit-tested in `apps/web/tests/unit/tokens-contrast.test.ts`.

## Principles
1. **Familiar first.** Use shadcn primitives and patterns as shipped (`components/ui`). Distinction comes from spacing, type and states, not from a theme.
2. **Colour only for state.** The UI is neutral and the primary is black/white. Green, amber, red and slate appear only as dots, 3px row stripes (UI brief §2), meters, numbers and 11% tints (`tint-*`).
3. **Tables are the product.** The table header is sticky, numbers are tabular and right-aligned, actions appear on row hover, and `j/k/Enter` move through rows.
4. **Nothing jumps.** Skeletons match the final layout, and optimistic actions show a toast with undo.

## Tokens

| Token | Light | Dark |
|---|---|---|
| background | `#ffffff` | `#0a0a0a` |
| foreground | `#0a0a0a` | `#fafafa` |
| card | `#ffffff` | `#141414` |
| muted / accent / secondary | `#f5f5f5` | `#262626` |
| muted-foreground | `#6b6b6b` | `#a1a1a1` |
| primary / primary-foreground | `#171717` / `#fafafa` | `#e5e5e5` / `#171717` |
| border / input | `#e5e5e5` | `rgb(255 255 255 / .10)` / `/.15` |
| ring | `#a3a3a3` | `#737373` |
| sidebar / sidebar-accent | `#fafafa` / `#f0f0f0` | `#121212` / `#222222` |
| selected row | `#f5f5f5` | `#1f1f1f` |
| replay band / text | `#fffbeb` / `#92400e` | `#241a06` / `#fcd34d` |
| ok · risk · late · wait · idle | `#15803d` · `#b45309` · `#d32222` · `#4a6488` · `#6b6b6b` | `#4ade80` · `#fbbf24` · `#f87171` · `#93aacb` · `#a1a1a1` |

- **Radius:** `--radius: 0.625rem`. Cards use `rounded-xl`, controls `rounded-md`, and dots and avatars are fully round.
- **Elevation:** `shadow-xs` on cards and controls, `shadow-sm` on hovered metric cards, `shadow-md` only on floating layers (popover, menu, toast).
- **Type:**
  - Geist Sans for the UI and Geist Mono for PO lines, item codes and accounts. Both are self-hosted via the `geist` package, with no CDN.
  - The scale is 12 / 13 / 14 (base) / 16 / 20 / 28 px.
  - Weights are 400, 500 and 600. Figures are tabular everywhere.
- **Motion** (all off under `prefers-reduced-motion`; durations, delays and sparkline animation are all disabled):
  - **Screen entry:** each route rises 6px while fading in, over 360 ms (`app/(app)/template.tsx`, `animate-rise`). Metric cards stagger 45 ms apart (`stagger-children`), and draft cards rise in turn (`--i`).
  - **Buttons:** colour, shadow and transform transitions over 150 ms; a press shrinks them to `scale(0.97)`; icons grow to 1.1× on hover. The primary button also lifts 1px and gains `shadow-md` on hover.
  - **Cards:** metric cards lift 2px with `shadow-md` on hover, and draft cards deepen their border and shadow.
  - **Panels:** action links slide their arrow 2px.
  - **Sidebar:** icons scale to 1.1× on hover, and count badges `animate-pop` when their number changes.
  - **Table rows:** row actions fade and slide in on hover or keyboard focus.
  - **Sparklines:** they draw in over 700 ms.
- **Icons:** Lucide at 16px, stroke 1.75.

## Components (as built)
- **Sidebar** (`shell/sidebar.tsx`):
  - 240px, collapsible to a 52px icon rail, and always icons-only below `md`.
  - Header: a logo tile and the name "Innova / Supplier follow-up".
  - Nav: a "Planning" group of `h-8 rounded-md` items. The active item is `bg-sidebar-accent`; counts are small bordered badges.
  - Foot: the light/dark/system segmented toggle, the collapse button, and the user's avatar initials, name, role and sign-out.
- **Top bar** (`shell/top-bar.tsx`): sticky with a translucent blurred background. It holds the page title, a "Synthetic data" pill, the search field (opens ⌘K) and the as-of date button, which turns amber when replaying.
- **Replay band:** a 36px amber strip under the top bar ("Replay · Viewing 30 Jun 2025 as it looked then · Back to today").
- **Metric card** (`data/kpi-tile.tsx`, `KpiStrip`):
  - A label with a trend badge (TrendingUp/Down plus the week-on-week delta, green when improving).
  - A 3xl number, coloured only when it carries a state.
  - "vs last week" and an 80×24 sparkline, as required by the brief.
- **Panel** (`data/panel.tsx`): a rounded-xl card with a 48px header (semibold title, muted action link).
- **PageIntro:** a one-sentence answer plus small stat cards.
- **DataTable:**
  - A rounded-xl card holding the table.
  - Header labels are 12px, medium weight, muted.
  - Rows are 48px with hover `muted/60`; the selected row uses `bg-selected`.
  - The state is shown as a 3px left stripe plus a dot.
  - Sticky left columns, a virtualised body, and an ARIA grid.
- **Filters:** a segmented control (muted track, white active pill) for scope and horizon. Dashed outline chips mark inactive filters and turn solid when a filter is active. Saved views and column chooser buttons sit alongside.
- **Meters** (`TickField`, `RiskBar`, `RateBar`): a 64×6 rounded track filled with the tone colour, next to the number.
- **RelDate:** "in 3 wd · 12 Mar". A superseded promise is shown struck through in 11px muted text above the current date, and screen readers hear "was …, now".
- **Promise history** (`line-detail/carbon-stack.tsx`): a stack of rounded cards with the latest promise on top. Up to two earlier copies peek out below it, struck through, each labelled "Superseded promise" for screen readers.
- **Detail sheet:** a right-hand sheet at 60vw with no backdrop blur, holding a grid of facts, actions, risk reasons, the promise chart with the history stack, a timeline and downstream orders.
- **DraftCard:** a rounded-xl card holding the trigger, the PO line, the supplier, a language badge, the draft preview on `muted/50`, and Approve (primary), Edit (outline) and Reject (ghost).

## Binding constraints from `docs/ui-design-brief.md`
These still apply:
- tables first
- colour only for state
- keyboard-first
- dates shown relative and absolute, in working days
- detail in a right-hand sheet
- KPI sparklines
- 3px row state stripes
- theme toggle at the foot of the sidebar
- AA contrast in both themes
- fonts served locally (on-prem)

The brief's original IBM Plex and blue accent are superseded by Geist and the neutral primary (decided 27 Oct 2026).
