import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { makeCard, makeDecided, makeEvents } from "../test/fixtures";
import { UncertainMark } from "../ui/Badges";
import { casesFrom, riskFrom } from "./adapt";
import { actionKey, flagsOf, reasonOf, UNCERTAINTY_FLAGS } from "./uncertainty";

describe("flagsOf: the engine's flags, known ones only, in the engine's order", () => {
  it.each([
    [undefined, []],
    [null, []],
    ["", []],
    [[], []],
    ["stock_decisive", ["stock_decisive"]],
    ["link_uncertain,need_date_uncertain", ["need_date_uncertain", "link_uncertain"]],
    [["supply_uncertain", "mrp_moved", "something_new"], ["mrp_moved", "supply_uncertain"]],
  ] as const)("%j -> %j", (value, expected) => {
    expect(flagsOf(value)).toEqual(expected);
  });
});

describe("actionKey: an accept with a flag is never a plain accept", () => {
  it.each([
    ["accept", [], "accept"],
    ["accept", ["stock_decisive"], "accept_check"],
    ["chase", ["stock_decisive"], "chase"],
    ["ask_partial", [], "ask_partial"],
  ] as const)("%s with %j -> %s", (action, flags, expected) => {
    expect(actionKey(action, flags)).toBe(expected);
  });

  it("has a reason in both languages for every flag", () => {
    for (const flag of UNCERTAINTY_FLAGS) {
      const reason = reasonOf(flag);
      expect(reason.en.length).toBeGreaterThan(10);
      expect(reason.it.length).toBeGreaterThan(10);
    }
  });
});

describe("the adapter carries the flags to the case and the risk row", () => {
  it("shows no impact found - check and keeps the flags on the case", () => {
    const events = makeEvents([
      makeCard(1, { action: "accept", uncertainty: ["need_date_uncertain"], reason_line: null }),
      makeCard(2, { action: "accept", reason_line: null }),
    ]);
    const cases = casesFrom(events, makeDecided());
    expect(cases[0].action).toEqual({ en: "No impact found — check", it: "Nessun impatto rilevato — da verificare" });
    expect(cases[0].live?.uncertainty).toEqual(["need_date_uncertain"]);
    expect(cases[1].action).toEqual({ en: "No impact found — keep monitoring", it: "Nessun impatto rilevato — da monitorare" });
    expect(cases[1].live?.uncertainty).toEqual([]);
    const risk = riskFrom(events);
    expect(risk.orders[0].next_step.en).toBe("No impact found — check");
  });
});

describe("UncertainMark: a badge with the first reason, all of them for screen readers", () => {
  it("renders nothing without a flag", () => {
    const { container } = render(<UncertainMark flags={[]} lang="en" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the first reason and counts the others", () => {
    render(<UncertainMark flags={["mrp_moved", "stock_decisive"]} lang="en" />);
    const mark = screen.getByText(/uncertain: need date may have moved/);
    expect(mark).toHaveTextContent("(+1)");
    expect(mark.closest(".uncertain-mark")).toHaveAttribute("data-flags", "mrp_moved,stock_decisive");
    expect(screen.getByText(/the stock reading decides it/)).toHaveClass("sr-only");
  });
});
