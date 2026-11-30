import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PromiseMark } from "../api/engine";
import { PromiseBadge } from "./Badges";

const PROMISE: PromiseMark = {
  doc_id: "e-1:0",
  sent_date: "2025-06-10",
  confirmed_date: "2025-07-01",
  confirmed_qty: 50,
  source: "planner",
  late: true,
  case: true,
};

describe("PromiseBadge: the PO line's recorded confirmed promise (30 Nov 2026)", () => {
  it("names the delay case made from a confirmation", () => {
    render(<PromiseBadge promise={PROMISE} lang="en" />);
    const badge = screen.getByText("From confirmation");
    expect(badge.closest("[data-promise]")).toHaveAttribute("data-promise", "case");
    expect(badge.closest("[data-promise]")).toHaveAttribute("title", "The supplier's confirmation gives 01/07/2025 (recorded by a planner), later than the original promise.");
  });

  it.each([
    [{ late: false, source: "auto" as const }, "on_time", "Confirmed by the supplier: 01/07/2025"],
    [{ late: true, source: "planner" as const }, "late", "Confirmed later: 01/07/2025"],
  ])("a confirmed line that is not the case: %j", (over, kind, text) => {
    render(<PromiseBadge promise={{ ...PROMISE, case: false, ...over }} lang="en" />);
    expect(screen.getByText(text).closest("[data-promise]")).toHaveAttribute("data-promise", kind);
  });

  it("nothing without a promise; Italian", () => {
    const { container } = render(<PromiseBadge promise={null} lang="en" />);
    expect(container).toBeEmptyDOMElement();
    render(<PromiseBadge promise={PROMISE} lang="it" />);
    expect(screen.getByText("Da conferma")).toBeInTheDocument();
  });
});
