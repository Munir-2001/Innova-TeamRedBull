import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import { session } from "../api/session";
import type { EventDetail as Detail, ImpactLink } from "../api/types";
import { DAY, makeDecision, makeDetail, makeDraft, makeLink, makeMe, withStock } from "../test/fixtures";
import { EventDetail, customerLines, stockLine } from "./EventDetail";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const KEY = "announced-1";
const ROUTE = { page: "event", key: KEY, asOf: DAY, mode: "announced" } as const;
const notify = vi.fn();

function show(detail: Detail = makeDetail(), links: ImpactLink[] = [makeLink(1)], over: Partial<Parameters<typeof EventDetail>[0]> = {}) {
  mocked.event.mockResolvedValue(detail);
  if (!mocked.links.getMockImplementation()) mocked.links.mockResolvedValue({ key: KEY, items: links, total: links.length });
  if (!mocked.decisions.getMockImplementation()) mocked.decisions.mockResolvedValue({ key: KEY, items: [] });
  if (!mocked.mrp.getMockImplementation()) mocked.mrp.mockResolvedValue({ key: KEY, orders: links.length, with_proposal: 0, items: [] });
  return render(<EventDetail me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} {...over} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  notify.mockReset();
  vi.spyOn(session, "copy").mockResolvedValue();
  vi.spyOn(session, "openMail").mockImplementation(() => {});
});

describe("event detail: what the engine computed, labelled", () => {
  it("opens with three reads and no draft call", async () => {
    show();
    expect(await screen.findByRole("heading", { level: 1, name: "SUP-1" })).toBeInTheDocument();
    expect(mocked.event).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocked.links).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocked.decisions).toHaveBeenCalledWith(DAY, KEY);
    expect(mocked.draft).not.toHaveBeenCalled();
    expect(mocked.decide).not.toHaveBeenCalled();
    // the fixed line is there before any draft or decision
    expect(screen.getByTestId("nothing-sent")).toHaveTextContent("Nothing is sent by the tool: you decide what leaves your mailbox.");
  });

  it("every computed date and number carries 'our estimate', also when the engine flag is off", async () => {
    show(makeDetail({ arrival: { ...makeDetail().arrival, estimated: false } }));
    const summary = await screen.findByRole("region", { name: "Event summary" });
    expect(within(screen.getByTestId("arrivals")).getByText("our estimate")).toBeInTheDocument();
    expect(within(summary).getAllByText("our estimate")).toHaveLength(2); // expected arrival, delay
    expect(within(screen.getByTestId("impact-counts")).getByText("our estimate")).toBeInTheDocument();
    const path = await waitFor(() => {
      const found = document.querySelector("li[data-link]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(within(path).getAllByText("our estimate")).toHaveLength(3); // cover, new end, margin
  });

  it("a partial split shows two arrivals", async () => {
    const base = makeDetail();
    show(makeDetail({ arrival: { ...base.arrival, arrivals: [{ on: "2025-06-23", qty: 4 }, { on: "2025-07-04", qty: 6 }] }, proposal: { ...base.proposal, action: "ask_partial", partial_qty: 4, partial_by: "2025-06-23" } }));
    const arrivals = await screen.findByTestId("arrivals");
    expect(arrivals).toHaveAttribute("data-split", "true");
    expect(arrivals).toHaveTextContent("4 on 23/06/2025");
    expect(arrivals).toHaveTextContent("6 on 04/07/2025");
    expect(screen.getByRole("region", { name: "Proposal" })).toHaveTextContent("Partial: 4 by 23/06/2025");
  });

  it.each([
    ["ok", withStock("ok", "stock on hand: 8 (our estimate, balance of 2025-06-16)", { it: "giacenza: 8 (nostra stima, saldo del 16/06/2025)", en: "stock on hand: 8 (our estimate, balance of 16/06/2025)" }), "stock on hand: 8 (our estimate, balance of 16/06/2025)"],
    ["negative", withStock("negative", "stock on hand: negative, counted as 0 (our estimate, balance of 2025-06-16)", { it: "giacenza negativa: contata come 0 (nostra stima, saldo del 16/06/2025)", en: "stock on hand negative: counted as 0 (our estimate, balance of 16/06/2025)" }), "stock on hand negative: counted as 0 (our estimate, balance of 16/06/2025)"],
    ["unknown", withStock("unknown_stale", "stock unknown: worst case (unknown_stale)", { it: "giacenza sconosciuta: caso peggiore (saldo troppo vecchio)", en: "stock unknown: worst case (the stock balance is too old)" }, false), "stock unknown: worst case (the stock balance is too old)"],
  ])("stock %s: the API's line as given", async (_name, over, text) => {
    show(makeDetail(over));
    expect(await screen.findByTestId("stock-line")).toHaveTextContent(text);
    expect(screen.getByTestId("stock-line").textContent).toBe(text);
  });

  it("stock off (no note): no stock line, not a zero", async () => {
    show(makeDetail());
    await screen.findByRole("region", { name: "Event summary" });
    expect(screen.queryByTestId("stock-line")).toBeNull();
    expect(screen.queryByText("Stock")).toBeNull();
    expect(stockLine(makeDetail({ supply: undefined }), "en")).toBeNull();
  });

  it("the stock line follows the language, with nothing computed here", () => {
    const detail = makeDetail(withStock("ok", "stock on hand: 8 (our estimate, balance of 2025-06-16)", { it: "riga italiana", en: "english line" }));
    expect(stockLine(detail, "it")).toBe("riga italiana");
    expect(stockLine(detail, "en")).toBe("english line");
  });

  it("the impact tree has one row per link, with source and confidence badges", async () => {
    const links = [
      makeLink(1),
      makeLink(2, { demand_source: "bom", customer_link_source: "bom", confidence: "medium", customer_slack: 6 }),
      makeLink(3, { hit: false, delay_days: 0, customer_slack: 12, customer_link_source: "as_built" }),
      makeLink(4, { cn: null, ca: null, cr: null, customer: null, customer_due: null, customer_slack: null, customer_link_source: "none" }),
    ];
    show(makeDetail(), links);
    const tree = await screen.findByRole("list", { name: "Component → production → customer" });
    const rows = within(tree).getAllByRole("listitem");
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent("as built");
    expect(rows[0]).toHaveTextContent("MRP pegging");
    expect(rows[0]).toHaveTextContent("confidence high");
    expect(rows[0]).toHaveTextContent("Late");
    expect(rows[1]).toHaveTextContent("BOM");
    expect(rows[1]).toHaveTextContent("confidence medium");
    expect(rows[1]).toHaveTextContent("On time");
    expect(rows[2]).toHaveTextContent("Not affected");
    expect(rows[3]).toHaveTextContent("No customer line linked");
    expect(screen.getByTestId("links-count")).toHaveTextContent("links shown: 4 of 4");
    // one row per customer line; late by the engine's rule (hit and a negative margin)
    expect(document.querySelectorAll("tr[data-customer-line]")).toHaveLength(3);
    expect(document.querySelectorAll('tr[data-customer-line][data-late="true"]')).toHaveLength(1);
    expect(screen.getByRole("columnheader", { name: /Status/ })).toHaveAttribute("scope", "col");
  });

  it("a long tree is drawn in steps and says n of total", async () => {
    const links = Array.from({ length: 130 }, (_, i) => makeLink(i + 1));
    show(makeDetail(), links);
    expect(await screen.findByTestId("links-count")).toHaveTextContent("links shown: 100 of 130");
    await userEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(screen.getByTestId("links-count")).toHaveTextContent("links shown: 130 of 130");
    expect(document.querySelectorAll("li[data-link]")).toHaveLength(130);
  });

  it("customer lines keep the tightest margin of their links", () => {
    const lines = customerLines([
      makeLink(1, { cn: "C1", customer_slack: 3, hit: true }),
      makeLink(2, { cn: "C1", customer_slack: -2, hit: true }),
      makeLink(3, { cn: "C2", customer_slack: -5, hit: false }),
    ]);
    expect(lines.map((l) => [l.id, l.slack, l.late])).toEqual([
      ["2025/C1/1", -2, true],
      ["2025/C2/1", -5, false],
    ]);
  });
});

describe("event detail: the draft", () => {
  it("link by hand: the mark, the impact, and no draft box", async () => {
    show(makeDetail({ link_by_hand: true, link_confidence: "medium" }));
    expect(await screen.findByTestId("no-draft")).toHaveTextContent("No draft: check the email → PO link by hand first.");
    expect(screen.getAllByText("check the link by hand").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByRole("button", { name: "Show draft" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Draft text" })).toBeNull();
    expect(await screen.findByRole("list", { name: "Component → production → customer" })).toBeInTheDocument();
    expect(mocked.draft).not.toHaveBeenCalled();
  });

  it("is fetched once, on the click, and not again on a re-render", async () => {
    mocked.draft.mockResolvedValue(makeDraft());
    const view = show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    expect(await screen.findByRole("textbox", { name: "Draft text" })).toHaveValue("Test body of the draft.");
    view.rerender(<EventDetail me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} />);
    expect(mocked.draft).toHaveBeenCalledTimes(1);
    expect(mocked.draft).toHaveBeenCalledWith(DAY, KEY, "announced", "en");
  });

  it("the agent's refusal is shown, with no text box", async () => {
    mocked.draft.mockResolvedValue(makeDraft({ drafted: false, refused_reason: "link confidence is not high", body: "", subject: "", source: "none" }));
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    expect(await screen.findByText(/No draft for this item\. link confidence is not high/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Draft text" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy draft" })).toBeNull();
  });

  it("copy and open log the kind and the language: the edited text is never posted", async () => {
    mocked.draft.mockResolvedValue(makeDraft({ language: "it" }));
    mocked.draftUse.mockResolvedValue({ entry_id: 5, kind: "draft_copied" });
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    const box = await screen.findByRole("textbox", { name: "Draft text" });
    await userEvent.clear(box);
    await userEvent.type(box, "My own words");
    await userEvent.click(screen.getByRole("button", { name: "Copy draft" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Draft copied"));
    expect(session.copy).toHaveBeenCalledWith("Test subject\n\nMy own words");
    await userEvent.click(screen.getByRole("button", { name: "Open in mail app" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Draft opened in your mail app"));
    expect(session.openMail).toHaveBeenCalledWith("Test subject", "My own words");
    expect(mocked.draftUse.mock.calls).toEqual([
      [DAY, KEY, "announced", { kind: "draft_copied", language: "it", event_key: "ek-1" }],
      [DAY, KEY, "announced", { kind: "draft_opened", language: "it", event_key: "ek-1" }],
    ]);
    expect(JSON.stringify(mocked.draftUse.mock.calls)).not.toContain("My own words");
  });

  it("no draft for an accept proposal, nor for a role that cannot act", async () => {
    const base = makeDetail();
    const view = show(makeDetail({ proposal: { ...base.proposal, action: "accept", urgency: "Low" } }));
    await screen.findByRole("region", { name: "Proposal" });
    expect(screen.queryByRole("button", { name: "Show draft" })).toBeNull();
    view.unmount();
    show(makeDetail(), [makeLink(1)], { me: makeMe({ capabilities: ["export"] }) });
    await screen.findByRole("region", { name: "Proposal" });
    expect(screen.queryByRole("button", { name: "Show draft" })).toBeNull();
    expect(screen.getByText("Your role cannot record decisions.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });
});

describe("event detail: the decision", () => {
  it("accept posts once, locks the buttons while saving, then the log shows the row", async () => {
    let done: (value: { entry_id: number; logged_at: string }) => void = () => {};
    mocked.decide.mockReturnValue(new Promise((resolve) => (done = resolve)));
    mocked.decisions.mockResolvedValueOnce({ key: KEY, items: [] }).mockResolvedValue({ key: KEY, items: [makeDecision(9)] });
    show();
    expect(await screen.findByText("No decision yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    for (const button of screen.getAllByRole("button", { name: "Saving…" })) expect(button).toBeDisabled();
    expect(screen.getAllByRole("button", { name: "Saving…" })).toHaveLength(3);
    done({ entry_id: 9, logged_at: "2025-06-16T10:00:00Z" });
    await waitFor(() => expect(document.querySelectorAll("li[data-decision]")).toHaveLength(1));
    expect(mocked.decide).toHaveBeenCalledTimes(1);
    expect(mocked.decide).toHaveBeenCalledWith(DAY, KEY, "announced", { planner_action: "accept", event_key: "ek-1", reason: "" });
    expect(notify).toHaveBeenCalledWith("Decision recorded");
    expect(document.querySelector("li[data-decision]")).toHaveTextContent("16/06/2025");
  });

  it.each(["Edit", "Reject"])("%s needs a reason: nothing is posted without one", async (name) => {
    show();
    await userEvent.click(await screen.findByRole("button", { name }));
    expect(await screen.findByText("Give a reason for an edit or a rejection.")).toBeInTheDocument();
    expect(mocked.decide).not.toHaveBeenCalled();
    mocked.decide.mockResolvedValue({ entry_id: 1, logged_at: "2025-06-16T10:00:00Z" });
    await userEvent.type(screen.getByRole("textbox", { name: /Reason/ }), " partial first ");
    await userEvent.click(screen.getByRole("button", { name }));
    await waitFor(() => expect(mocked.decide).toHaveBeenCalledTimes(1));
    expect(mocked.decide.mock.calls[0][3]).toEqual({ planner_action: name.toLowerCase(), event_key: "ek-1", reason: "partial first" });
  });

  it("409: the data changed, with a reload that reads everything again", async () => {
    mocked.decide.mockRejectedValue(new ApiError("changed", 409));
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    expect(await screen.findByText(/The data changed since this page was loaded/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(mocked.event).toHaveBeenCalledTimes(2));
    expect(mocked.links).toHaveBeenCalledTimes(2);
  });

  it("the log names a simulated decision", async () => {
    mocked.decisions.mockResolvedValue({ key: KEY, items: [makeDecision(1, { planner_action: "reject", reason: "wrong line", sim_id: "sim-1" })] });
    show();
    const row = await waitFor(() => {
      const found = document.querySelector("li[data-decision]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(row).toHaveTextContent("Reject");
    expect(row).toHaveTextContent("wrong line");
    expect(row).toHaveTextContent("simulation sim-1");
  });
});

describe("event detail: states", () => {
  it.each([
    ["not_found", 404, "This item is no longer on the day's list.", "Back to Supplier follow-up"],
    ["after_data", 422, "This day is after the data. Pick a day up to 30/12/2025.", "Go to 30/12/2025"],
    ["data_unavailable", 503, "The data is not available right now.", "Try again"],
  ] as const)("%s", async (code, status, text, action) => {
    mocked.event.mockRejectedValue(new ApiError(code, status));
    mocked.links.mockRejectedValue(new ApiError(code, status));
    mocked.decisions.mockRejectedValue(new ApiError(code, status));
    render(<EventDetail me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByText(action)).toBeInTheDocument();
  });

  it("has the assistant on the event, which asks nothing until a click", async () => {
    show();
    expect(await screen.findByRole("region", { name: "Ask about this delay" })).toBeInTheDocument();
    expect(mocked.ask).not.toHaveBeenCalled();
  });

  it("is in Italian with the estimate label", async () => {
    show(makeDetail(), [makeLink(1)], { lang: "it" });
    const summary = await screen.findByRole("region", { name: "Riepilogo evento" });
    expect(within(summary).getAllByText("nostra stima")).toHaveLength(2);
    expect(screen.getByTestId("nothing-sent")).toHaveTextContent("Nulla viene inviato dallo strumento: decidi tu cosa esce dalla tua casella.");
  });
});

describe("event detail: live data (descriptions, server totals, email text, Cyberplan)", () => {
  it("shows the item description next to the code, on the event and in the tree", async () => {
    mocked.links.mockResolvedValue({ key: KEY, items: [makeLink(1)], total: 1, item_descriptions: { "COMP-1": "Invented component", "FG-1": "Invented product" } });
    show(makeDetail({ item_descriptions: { "ITEM-1": "Invented item" } }));
    const summary = await screen.findByRole("region", { name: "Event summary" });
    expect(within(summary).getByTestId("item-description")).toHaveTextContent("Invented item");
    const path = await waitFor(() => {
      const found = document.querySelector("li[data-link]");
      expect(found).not.toBeNull();
      return found as HTMLElement;
    });
    expect(path).toHaveTextContent("Invented component");
    expect(path).toHaveTextContent("FG-1 · Invented product");
  });

  it("no description: the code alone", async () => {
    show();
    const summary = await screen.findByRole("region", { name: "Event summary" });
    expect(within(summary).queryByTestId("item-description")).toBeNull();
  });

  it("the customer-line counts are the server's, never a page's", async () => {
    mocked.links.mockResolvedValue({ key: KEY, items: [makeLink(1)], total: 40, customer_lines_total: 5, customer_lines_late: 3 });
    show();
    const caption = await screen.findByTestId("customer-lines-caption");
    expect(caption).toHaveTextContent("late: 3 of 5");
    expect(caption).toHaveTextContent("lines shown: 1 of 5");
  });

  it("the email text: no box while the switch is off, nor for a predicted item", async () => {
    show();
    await screen.findByRole("region", { name: "Event summary" });
    expect(screen.queryByTestId("email-box")).toBeNull();
    for (const call of Object.values(mocked)) call.mockReset();
    show(makeDetail({ source: "predicted" }), [makeLink(1)], { me: makeMe({ show_email_text: true }) });
    await screen.findAllByRole("region", { name: "Event summary" });
    expect(screen.queryByTestId("email-box")).toBeNull();
    expect(mocked.emailText).not.toHaveBeenCalled();
  });

  it("the email text: asked on the click only, shown read-only, hidden again", async () => {
    mocked.emailText.mockResolvedValue({ key: KEY, email_id: "1", body: "Invented email text\nsecond line" });
    show(makeDetail(), [makeLink(1)], { me: makeMe({ show_email_text: true }) });
    const box = await screen.findByTestId("email-box");
    expect(mocked.emailText).not.toHaveBeenCalled();
    await userEvent.click(within(box).getByRole("button", { name: "Show the email" }));
    expect(await screen.findByTestId("email-text")).toHaveTextContent("Invented email text");
    expect(mocked.emailText).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(screen.queryByRole("textbox", { name: /email/i })).toBeNull(); // read-only, not editable
    await userEvent.click(within(box).getByRole("button", { name: "Hide the email" }));
    expect(screen.queryByTestId("email-text")).toBeNull();
  });

  it("the email text: an error is a message, not a crash", async () => {
    mocked.emailText.mockRejectedValue(new ApiError("not_found", 404));
    show(makeDetail(), [makeLink(1)], { me: makeMe({ show_email_text: true }) });
    await userEvent.click(await screen.findByRole("button", { name: "Show the email" }));
    expect(await within(screen.getByTestId("email-box")).findByRole("alert")).toBeInTheDocument();
  });

  it("Cyberplan's proposal sits in its own column next to our estimate", async () => {
    mocked.mrp.mockResolvedValue({
      key: KEY,
      orders: 2,
      with_proposal: 1,
      items: [{ prod_code: "PROD-TEST-1", prod_item: "FG-1", new_completion: "2025-07-05", mrp_due: "2025-07-10", mrp_start: "2025-07-01", mrp_qty: 4, mrp_exported_on: "2025-06-12" }],
    });
    show();
    const section = await screen.findByTestId("mrp-section");
    expect(await within(section).findByTestId("mrp-count")).toHaveTextContent("with a proposal: 1 of 2 production orders");
    expect(within(section).getByTestId("our-estimate")).toHaveTextContent("05/07/2025");
    expect(within(section).getByTestId("mrp-due")).toHaveTextContent("10/07/2025");
    expect(within(section).getByRole("columnheader", { name: /our estimate/ })).toBeInTheDocument();
    expect(mocked.mrp).toHaveBeenCalledWith(DAY, KEY, "announced");
  });

  it("no Cyberplan message known on the day: says so", async () => {
    show();
    const section = await screen.findByTestId("mrp-section");
    expect(await within(section).findByText(/No Cyberplan move message is known/)).toBeInTheDocument();
  });
});
