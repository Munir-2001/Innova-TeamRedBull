---
version: 1
slug: "apps-web"
primary_target: "apps/web"
related_targets: []
---

# Surface: Innova · Follow-up web app (apps/web, all screens)

Scope and mode: Operate. The whole authenticated app.
Audience and job: Innova material planners at an office desk doing morning triage (see PRODUCT.md).
Constraints: PRODUCT.md, plus the working rules of docs/ui-design-brief.md.

## Direction contract
THESIS: The category standard, executed impeccably. Shadcn/ui at the polish of Vercel's dashboard, so planners trust it at first sight. Distinction comes from craft: spacing, type and states. There is no themed world.
OWN-WORLD:
- Geist and Geist Mono; neutral greys; black/white primary.
- Rounded-xl cards with 1px borders and shadow-xs, plus a subtle to-card gradient on metric cards.
- A light #fafafa sidebar with rounded-md active items and count badges.
- Segmented controls on a muted track.
- Amber replay band.
- Colour only for state.
STORY: The planner opens Today, reads the sentence and four metric cards, approves drafts inline, and opens a line in a right-hand sheet that shows the promise history and timeline.
FIRST VIEWPORT (Today, 1440x900):
- Sidebar on the left: logo tile, the "Planning" group with counts, user at the foot.
- Top bar: page title, search field (⌘K) and as-of date button.
- When replaying, an amber band below the top bar.
- The greeting sentence, then four metric cards (number, trend badge, sparkline).
- Below them, the Approve now and At risk this week cards.
- The primary action is the black Approve button.
FORM: Canon (standing exit) chosen by the user after rejecting the rolled direction (seed:5d40074d4aaf990d). References: shadcn dashboard-01 and the Vercel dashboard.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
