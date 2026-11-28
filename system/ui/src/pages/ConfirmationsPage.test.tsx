import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { ConfirmationRow, ConfirmationsResponse } from "../api/engine";
import { DAY, makeMe } from "../test/fixtures";
import { ConfirmationsPage, hasReply, reasonText } from "./ConfirmationsPage";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ROUTE = { page: "confirmations", asOf: DAY, mode: "announced" } as const;

function row(n: number, over: Partial<ConfirmationRow> = {}): ConfirmationRow {
  return {
    id: `e-${n}:0`,
    sent_date: "2025-06-10",
    section: "mismatched",
    reason: null,
    po_number: `PO-TEST-${n}`,
    supplier: `SUP-${n}`,
    verdict: "mismatch",
    severity: "high",
    fields: ["quantity", "date"],
    differences: [
      { field: "quantity", kind: "quantity", severity: "high", po_line_no: [1], po_value: "60", confirmed_value: "50", delta: "-10", days_late: null },
      { field: "date", kind: "date", severity: "high", po_line_no: [2], po_value: "10/12/2025", confirmed_value: "30/12/2025", delta: "+20 days", days_late: 20 },
    ],
    n_ok: 3,
    n_unknown: 0,
    notes: [],
    ...over,
  };
}

function answer(items: ConfirmationRow[], over: Partial<ConfirmationsResponse> = {}): ConfirmationsResponse {
  const counts = { mismatched: 0, matched: 0, to_check: 0 };
  for (const item of items) counts[item.section] += 1;
  return { as_of: DAY, available: true, check_version: "check-v1", counts, not_confirmation: 0, items, ...over };
}

const MATCHED = row(2, { section: "matched", verdict: "matched", severity: null, fields: [], differences: [], n_ok: 4 });
const TO_CHECK = row(3, { section: "to_check", verdict: null, severity: null, fields: [], differences: [], reason: "po_ref_unclear", po_number: null, supplier: null, n_ok: null });

function show(lang: "en" | "it" = "en") {
  return render(<ConfirmationsPage me={makeMe()} lang={lang} asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Confirmations list: the nightly check's verdicts in three tabs", () => {
  it("asks the server for the day and opens on Mismatched with PO vs confirmation values", async () => {
    mocked.confirmations.mockResolvedValue(answer([row(1), MATCHED, TO_CHECK], { not_confirmation: 2 }));
    show();
    const table = await screen.findByRole("table");
    expect(mocked.confirmations).toHaveBeenCalledWith(DAY);
    const tabs = screen.getByRole("tablist", { name: "Confirmation status" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Mismatched1", "To check1", "Matched1"]);
    expect(within(tabs).getByRole("tab", { name: /Mismatched/ })).toHaveAttribute("aria-selected", "true");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.getAttribute("data-row"))).toEqual(["e-1:0"]);
    expect(rows[0]).toHaveTextContent("PO-TEST-1");
    expect(rows[0]).toHaveTextContent("SUP-1");
    expect(rows[0]).toHaveTextContent("Quantity");
    expect(rows[0]).toHaveTextContent("60 → 50");
    expect(rows[0]).toHaveTextContent("10/12/2025 → 30/12/2025");
    expect(rows[0]).toHaveTextContent("20 days late");
    expect(screen.getByText("2 documents were not confirmations.")).toBeInTheDocument();
  });

  it("the other tabs: matched with its count of checks, to check with the reason", async () => {
    mocked.confirmations.mockResolvedValue(answer([row(1), MATCHED, TO_CHECK]));
    show();
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("tab", { name: /Matched/ }));
    expect(screen.getByRole("row", { name: /PO-TEST-2/ })).toHaveTextContent("Every compared value matches (4 checks).");
    await userEvent.click(screen.getByRole("tab", { name: /To check/ }));
    const toCheck = screen.getAllByRole("row")[1];
    expect(toCheck).toHaveAttribute("data-section", "to_check");
    expect(within(toCheck).getByTestId("reason")).toHaveTextContent("The order number could not be told from the document.");
  });

  it("opens on the first tab with something in it", async () => {
    mocked.confirmations.mockResolvedValue(answer([MATCHED]));
    show();
    await screen.findByRole("table");
    expect(screen.getByRole("tab", { name: /Matched/ })).toHaveAttribute("aria-selected", "true");
  });

  it("an empty day and a server without the check say so", async () => {
    mocked.confirmations.mockResolvedValue(answer([]));
    const { unmount } = show();
    expect(await screen.findByTestId("empty-tab")).toHaveTextContent("No confirmation here up to 16/06/2025.");
    unmount();
    mocked.confirmations.mockResolvedValue(answer([], { available: false }));
    show();
    expect(await screen.findByTestId("no-store")).toHaveTextContent("No confirmation check is set up");
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("an error is shown with a retry", async () => {
    mocked.confirmations.mockRejectedValue(new ApiError("data_unavailable", 503));
    show();
    expect(await screen.findByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });

  it("Italian labels", async () => {
    mocked.confirmations.mockResolvedValue(answer([row(1)]));
    show("it");
    await screen.findByRole("table");
    expect(screen.getByRole("tab", { name: /Non conformi/ })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Ordine" })).toBeInTheDocument();
  });
});

describe("the suggested reply on a row", () => {
  it("is offered on mismatched rows and opens one reply at a time, on the click only", async () => {
    mocked.confirmations.mockResolvedValue(answer([row(1), row(4)]));
    mocked.confirmationReply.mockReturnValue(new Promise(() => {}));
    show();
    await screen.findByRole("table");
    expect(screen.getByRole("columnheader", { name: "Reply" })).toBeInTheDocument();
    expect(mocked.confirmationReply).not.toHaveBeenCalled();
    const [first, second] = screen.getAllByRole("button", { name: /Suggested reply/ });
    await userEvent.click(first);
    expect(mocked.confirmationReply).toHaveBeenCalledWith(DAY, "e-1:0", undefined);
    expect(document.querySelector('[data-reply-for="e-1:0"]')).not.toBeNull();
    expect(first).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(second);
    expect(document.querySelector('[data-reply-for="e-1:0"]')).toBeNull();
    expect(document.querySelector('[data-reply-for="e-4:0"]')).not.toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /Hide reply/ }));
    expect(document.querySelector("[data-reply-for]")).toBeNull();
  });

  it.each([
    [{ section: "mismatched" as const, reason: null }, true],
    [{ section: "to_check" as const, reason: "po_ref_unclear" }, true],
    [{ section: "to_check" as const, reason: "po_ambiguous" }, true],
    [{ section: "to_check" as const, reason: "po_other_supplier" }, true],
    [{ section: "to_check" as const, reason: "values_not_in_pdf" }, false],
    [{ section: "to_check" as const, reason: null }, false],
    [{ section: "matched" as const, reason: null }, false],
  ])("hasReply(%j) = %s", (r, want) => {
    expect(hasReply(r)).toBe(want);
  });

  it("a role without act_on_events gets no reply column", async () => {
    mocked.confirmations.mockResolvedValue(answer([row(1)]));
    render(<ConfirmationsPage me={makeMe({ capabilities: ["export"] })} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
    await screen.findByRole("table");
    expect(screen.queryByRole("columnheader", { name: "Reply" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Suggested reply/ })).not.toBeInTheDocument();
  });
});

describe("reasonText", () => {
  it.each([
    [{ reason: "po_ambiguous", verdict: null }, "Several orders have this number: pick the right one."],
    [{ reason: "reading_invalid_json", verdict: null }, "The PDF could not be read."],
    [{ reason: null, verdict: "not_checked" }, "Nothing could be compared (hidden or missing values)."],
    [
      { reason: null, verdict: "to_check" },
      "Nothing differs, but a quantity, price or date was not read or is not written in the PDF: check it.",
    ],
    [{ reason: "readings_disagree", verdict: null }, "Two readings of the PDF do not agree."],
    [{ reason: "something_new", verdict: null }, "Not compared."],
  ])("%j", (r, text) => {
    expect(reasonText(r, "en")).toBe(text);
  });
});
