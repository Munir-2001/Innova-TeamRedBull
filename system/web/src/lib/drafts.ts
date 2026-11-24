/** What the planner did with a supplier draft (one audit row each; nothing is ever sent by the tool). */
export const DRAFT_USES = ["draft_copied", "draft_opened"] as const;
export type DraftUse = (typeof DRAFT_USES)[number];
