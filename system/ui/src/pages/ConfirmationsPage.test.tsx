import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { ConfirmationAction, ConfirmationRow, ConfirmationStatus, ConfirmationsResponse } from "../api/engine";
import { DAY, makeMe } from "../test/fixtures";
import { ConfirmationsPage, actionsOf, hasReply, reasonText } from "./ConfirmationsPage";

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
    expect(mocked.confirmationReply).toHaveBeenCalledWith(DAY, "e-1:0", "en");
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

describe("the confirmation flow (30 Nov 2026): status chips and the planner's actions", () => {
  const LINES = [{ line_no: 1, confirmed_qty: 50, confirmed_date: "2025-12-30", deliveries: 1 }];
  const AUTO = row(5, { section: "matched", verdict: "matched", fields: [], differences: [], status: "confirmed_auto", recorded: { state: "confirmed", source: "auto", at: "2025-12-31T08:00:00Z", reason: null, lines: LINES }, values: LINES, can_record: true });
  const DIFFERS = row(6, { status: "mismatched", values: LINES, can_record: true });
  const TO_CHECK_VALUES = row(7, { section: "to_check", verdict: "to_check", fields: [], differences: [], reason: null, status: "to_check", values: LINES, can_record: true });
  const IGNORED = row(8, { section: "to_check", verdict: null, fields: [], differences: [], reason: "po_ref_unclear", status: "ignored", recorded: { state: "ignored", source: "planner", at: "2025-12-31T08:00:00Z", reason: null, lines: [] }, can_record: false });
  const done = (action: ConfirmationAction, status: ConfirmationStatus) => ({ id: "x", action, changed: true, status, recorded: null, entry_id: 1 });

  it.each([
    [{ section: "mismatched" as const, status: "mismatched" as const, can_record: true }, ["record"]],
    [{ section: "mismatched" as const, status: "mismatched" as const, can_record: false }, []],
    [{ section: "matched" as const, status: "matched" as const, can_record: true }, ["record"]],
    [{ section: "to_check" as const, status: "to_check" as const, can_record: true }, ["record", "ignore"]],
    [{ section: "to_check" as const, status: "to_check" as const, can_record: false }, ["ignore"]],
    [{ section: "matched" as const, status: "confirmed_auto" as const, can_record: true }, ["undo"]],
    [{ section: "mismatched" as const, status: "confirmed_planner" as const, can_record: true }, ["undo"]],
    [{ section: "to_check" as const, status: "ignored" as const, can_record: false }, ["undo"]],
    [{ section: "mismatched" as const, status: undefined, can_record: undefined }, []],
  ])("actionsOf(%j) = %j", (r, want) => {
    expect(actionsOf(r)).toEqual(want);
  });

  it("shows the status chip, the recorded values and the counts", async () => {
    mocked.confirmations.mockResolvedValue(answer([DIFFERS, AUTO], { status_counts: { confirmed_auto: 1, confirmed_planner: 0, mismatched: 1, matched: 0, to_check: 0, ignored: 0 } }));
    show();
    await screen.findByRole("table");
    expect(screen.getByTestId("status-counts")).toHaveTextContent("Recorded: 1 automatic · 0 by a planner · 0 ignored");
    expect(screen.getByTestId("status-chip")).toHaveTextContent("Differs");
    await userEvent.click(screen.getByRole("tab", { name: /Matched/ }));
    const auto = screen.getByRole("row", { name: /PO-TEST-5/ });
    expect(within(auto).getByTestId("status-chip")).toHaveTextContent("Confirmed (automatic)");
    expect(within(auto).getByTestId("recorded")).toHaveTextContent("Recorded: line 1 · 50 pcs · 30/12/2025");
    expect(within(auto).queryByRole("button", { name: /Record supplier/ })).not.toBeInTheDocument();
    expect(within(auto).getByRole("button", { name: /Undo/ })).toBeInTheDocument();
  });

  it("records the supplier's values of a mismatch (reason optional), then reloads the list", async () => {
    const notify = vi.fn();
    mocked.confirmations.mockResolvedValue(answer([DIFFERS]));
    mocked.confirmationAction.mockResolvedValue(done("record", "confirmed_planner"));
    render(<ConfirmationsPage me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} />);
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("button", { name: /Record supplier's values/ }));
    const form = screen.getByRole("group", { name: /Record what the supplier confirmed/ });
    expect(form).toHaveTextContent("line 1 · 50 pcs · 30/12/2025");
    expect(form).toHaveTextContent("the ERP and the MRP dates are not changed and no email goes out");
    await userEvent.click(within(form).getByRole("button", { name: "Record" }));
    expect(mocked.confirmationAction).toHaveBeenCalledWith(DAY, "e-6:0", "record", {});
    expect(notify).toHaveBeenCalledWith("Supplier's values recorded (in this tool only).");
    expect(mocked.confirmations).toHaveBeenCalledTimes(2);
  });

  it("a document to check needs a reason before it can be recorded; it can be ignored", async () => {
    mocked.confirmations.mockResolvedValue(answer([TO_CHECK_VALUES]));
    mocked.confirmationAction.mockResolvedValue(done("record", "confirmed_planner"));
    show();
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("button", { name: /Record supplier's values/ }));
    const form = screen.getByRole("group", { name: /Record what the supplier confirmed/ });
    const confirm = within(form).getByRole("button", { name: "Record" });
    expect(confirm).toBeDisabled();
    expect(screen.getByTestId("reason-needed")).toBeInTheDocument();
    await userEvent.type(within(form).getByRole("textbox"), " seen on the PDF ");
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    expect(mocked.confirmationAction).toHaveBeenCalledWith(DAY, "e-7:0", "record", { reason: "seen on the PDF" });
    mocked.confirmationAction.mockResolvedValue(done("ignore", "ignored"));
    await userEvent.click(await screen.findByRole("button", { name: /Not a confirmation/ }));
    expect(mocked.confirmationAction).toHaveBeenLastCalledWith(DAY, "e-7:0", "ignore", {});
  });

  it("undo on an ignored document; a repeated click says nothing changed; a failure says so", async () => {
    const notify = vi.fn();
    mocked.confirmations.mockResolvedValue(answer([IGNORED]));
    mocked.confirmationAction.mockResolvedValueOnce({ ...done("undo", "to_check"), changed: false });
    render(<ConfirmationsPage me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} />);
    await screen.findByRole("table");
    expect(screen.getByTestId("status-chip")).toHaveTextContent("Ignored");
    await userEvent.click(screen.getByRole("button", { name: /Undo/ }));
    expect(mocked.confirmationAction).toHaveBeenCalledWith(DAY, "e-8:0", "undo", {});
    expect(notify).toHaveBeenLastCalledWith("Nothing to change: already done.");
    mocked.confirmationAction.mockRejectedValueOnce(new ApiError("changed", 409));
    await userEvent.click(await screen.findByRole("button", { name: /Undo/ }));
    expect(notify).toHaveBeenLastCalledWith("The action was not saved.");
  });

  it("a role without act_on_events sees the status but no action", async () => {
    mocked.confirmations.mockResolvedValue(answer([DIFFERS]));
    render(<ConfirmationsPage me={makeMe({ capabilities: ["export"] })} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
    await screen.findByRole("table");
    expect(screen.getByTestId("status-chip")).toHaveTextContent("Differs");
    expect(screen.queryByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Record supplier|Undo|Not a confirmation/ })).not.toBeInTheDocument();
  });

  it("Italian chips and buttons", async () => {
    mocked.confirmations.mockResolvedValue(answer([DIFFERS]));
    show("it");
    await screen.findByRole("table");
    expect(screen.getByTestId("status-chip")).toHaveTextContent("Diverso");
    expect(screen.getByRole("button", { name: /Registra i valori del fornitore/ })).toBeInTheDocument();
  });
});
