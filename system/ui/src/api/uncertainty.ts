/**
 * The engine's uncertainty flags (steps/s09_proposal/uncertainty.py): what an answer rests on
 * that may be wrong. Presentation only: the flags come from the engine, never computed here. An
 * accept with a flag is shown "no impact found — check", never a plain accept.
 */
import type { Proposal } from "./engine";
import type { Bi } from "./types";
import { ui as labels } from "../labels";

export const UNCERTAINTY_FLAGS = ["need_date_uncertain", "mrp_moved", "stock_decisive", "supply_uncertain", "link_uncertain"] as const;
export type UncertaintyFlag = (typeof UNCERTAINTY_FLAGS)[number];

const REASON = {
  need_date_uncertain: "unc_need_date_uncertain",
  mrp_moved: "unc_mrp_moved",
  stock_decisive: "unc_stock_decisive",
  supply_uncertain: "unc_supply_uncertain",
  link_uncertain: "unc_link_uncertain",
} as const satisfies Record<UncertaintyFlag, keyof (typeof labels)["en"]>;

/** The known flags of an engine value (a list on the card, a comma-separated text on the detail), in the engine's order. */
export function flagsOf(value: readonly string[] | string | null | undefined): UncertaintyFlag[] {
  const raw = typeof value === "string" ? value.split(",") : (value ?? []);
  const seen = new Set(raw.map((f) => f.trim()));
  return UNCERTAINTY_FLAGS.filter((f) => seen.has(f));
}

/** The one-line reason of a flag, in both languages. */
export function reasonOf(flag: UncertaintyFlag): Bi {
  return { en: labels.en[REASON[flag]], it: labels.it[REASON[flag]] };
}

/** The label key of a proposal: an accept with a flag is "no impact found — check". */
export function actionKey(action: Proposal, flags: readonly UncertaintyFlag[]): Proposal | "accept_check" {
  return action === "accept" && flags.length > 0 ? "accept_check" : action;
}
