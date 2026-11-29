import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { EventCard, EventDetail as Detail, ImpactLink } from "../api/engine";
import { session } from "../api/session";
import { DAY, makeCard, makeDecided, makeDecision, makeDetail, makeDraft, makeEvents, makeLink, makeMe, withStock } from "../test/fixtures";
import { stockLine } from "./CaseExtras";
import { FollowUpPage } from "./FollowUpPage";
import type { PageProps } from "./props";

vi.mock("../api/client", async (original) => {
  const { mockClient } = await import("../test/mockClient");
  return mockClient(await original<typeof import("../api/client")>());
});

const mocked = vi.mocked(api);
const KEY = "announced-1";
const LIST = { page: "today", asOf: DAY, mode: "announced" } as const;
const OPEN = { page: "event", key: KEY, asOf: DAY, mode: "announced" } as const;
const notify = vi.fn();

function page(over: Partial<PageProps> = {}) {
  return <FollowUpPage me={makeMe()} lang="en" asOf={DAY} mode="announced" route={OPEN} notify={notify} onCountChange={() => {}} {...over} />;
}

/** The day's list (one card unless given), and the opened case's event, links, log and Cyberplan answers. */
function show(detail: Detail = makeDetail(), links: ImpactLink[] = [makeLink(1)], over: Partial<PageProps> = {}, cards: EventCard[] = [makeCard(1)]) {
  if (!mocked.events.getMockImplementation()) mocked.events.mockResolvedValue(makeEvents(cards));
  if (!mocked.dayDecisions.getMockImplementation()) mocked.dayDecisions.mockResolvedValue(makeDecided());
  mocked.event.mockResolvedValue(detail);
  if (!mocked.links.getMockImplementation()) mocked.links.mockResolvedValue({ key: KEY, items: links, total: links.length });
  if (!mocked.decisions.getMockImplementation()) mocked.decisions.mockResolvedValue({ key: KEY, items: [] });
  if (!mocked.mrp.getMockImplementation()) mocked.mrp.mockResolvedValue({ key: KEY, orders: links.length, with_proposal: 0, items: [] });
  return render(page(over));
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  notify.mockReset();
  vi.spyOn(session, "copy").mockResolvedValue();
  vi.spyOn(session, "openMail").mockImplementation(() => {});
});

describe("Supplier follow-up: the day's cases in Iadi's tabs", () => {
  it("lists the engine's items, by its priority, in the tab of their latest decision", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2, { source: "predicted", estimated: true }), makeCard(3, { action: "accept", urgency: "Low" }), makeCard(4, { link_by_hand: true })]));
    mocked.dayDecisions.mockResolvedValue(makeDecided(["announced-2", "accept"], ["announced-3", "accept"]));
    const counts: number[] = [];
    render(page({ route: LIST, onCountChange: (n: number) => counts.push(n) } as Partial<PageProps>));
    const tabs = await screen.findByRole("tablist", { name: "Case status" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["To do2", "Waiting1", "Resolved1"]);
    const rows = () => Array.from(document.querySelectorAll("a[data-row]")).map((a) => a.getAttribute("data-row"));
    expect(rows()).toEqual(["announced-1", "announced-4"]);
    expect(document.querySelector('a[data-row="announced-4"]')).toHaveTextContent("check the link by hand");
    expect(document.querySelector('a[data-row="announced-1"]')).toHaveAttribute("href", "#/events/announced-1?as_of=2025-06-16");
    await userEvent.click(within(tabs).getByRole("tab", { name: /Waiting/ }));
    expect(rows()).toEqual(["announced-2"]);
    expect(document.querySelector('a[data-row="announced-2"]')).toHaveTextContent("our estimate");
    expect(counts.at(-1)).toBe(2);
    // the list alone opens no case and asks for no draft
    expect(mocked.event).not.toHaveBeenCalled();
    expect(mocked.draft).not.toHaveBeenCalled();
  });

  it("search filters on the supplier, the PO line or the item", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2)]));
    mocked.dayDecisions.mockResolvedValue(makeDecided());
    render(page({ route: LIST }));
    await screen.findByRole("tablist", { name: "Case status" });
    await userEvent.type(screen.getByRole("textbox", { name: "Search suppliers, orders or items" }), "po-test-2");
    expect(Array.from(document.querySelectorAll("a[data-row]")).map((a) => a.getAttribute("data-row"))).toEqual(["announced-2"]);
  });

  it("an empty day says so, with the last day that has data", async () => {
    mocked.events.mockResolvedValue(makeEvents([]));
    mocked.dayDecisions.mockResolvedValue(makeDecided());
    render(page({ route: LIST }));
    expect(await screen.findByTestId("empty-day")).toHaveTextContent("No delay items on 16/06/2025.");
    expect(screen.getByRole("link", { name: "Go to 30/12/2025" })).toBeInTheDocument();
  });

  it("a key that is not on the day's list is not found, with the way back", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(2)]));
    mocked.dayDecisions.mockResolvedValue(makeDecided());
    render(page());
    expect(await screen.findByRole("alert")).toHaveTextContent("This item is no longer on the day's list.");
  });
});

describe("the opened case: what the engine computed, labelled", () => {
  it("opens with its reads and no draft call; nothing is sent", async () => {
    show();
    expect(await screen.findByRole("heading", { level: 1, name: "SUP-1" })).toBeInTheDocument();
    expect(mocked.event).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocked.links).toHaveBeenCalledWith(DAY, KEY, "announced");
    expect(mocked.decisions).toHaveBeenCalledWith(DAY, KEY);
    expect(mocked.draft).not.toHaveBeenCalled();
    expect(mocked.decide).not.toHaveBeenCalled();
    expect(screen.getByTestId("nothing-sent")).toHaveTextContent("Nothing is sent by the tool: you decide what leaves your mailbox.");
  });

  it("every computed date and number carries 'our estimate'", async () => {
    show(makeDetail({ arrival: { ...makeDetail().arrival, estimated: false } }));
    const summary = await screen.findByRole("region", { name: "Event summary" });
    expect(within(screen.getByTestId("arrivals")).getByText("our estimate")).toBeInTheDocument();
    expect(within(summary).getAllByText("our estimate")).toHaveLength(2); // expected arrival, delay
    expect(within(screen.getByTestId("impact-counts")).getByText("our estimate")).toBeInTheDocument();
    const column = document.querySelector("li[data-link]") as HTMLElement;
    expect(within(column).getAllByText("our estimate").length).toBeGreaterThanOrEqual(2); // new completion, customer margin
  });

  it("a partial split shows two arrivals and the partial proposal", async () => {
    const base = makeDetail();
    show(makeDetail({ arrival: { ...base.arrival, arrivals: [{ on: "2025-06-23", qty: 4 }, { on: "2025-07-04", qty: 6 }] }, proposal: { ...base.proposal, action: "ask_partial", partial_qty: 4, partial_by: "2025-06-23" } }));
    const arrivals = await screen.findByTestId("arrivals");
    expect(arrivals).toHaveAttribute("data-split", "true");
    expect(arrivals).toHaveTextContent("4 on 23/06/2025");
    expect(arrivals).toHaveTextContent("6 on 04/07/2025");
    expect(screen.getByRole("region", { name: "Proposal" })).toHaveTextContent("Partial: 4 by 23/06/2025");
  });

  it("accept shows the engine's 'accept until' date; other proposals do not", async () => {
    const base = makeDetail();
    const until = { ...base.impact.summary, accept_until: "2025-07-10" };
    show(makeDetail({ impact: { summary: until }, proposal: { ...base.proposal, action: "accept", partial_qty: null, partial_by: null } }));
    expect(await screen.findByTestId("accept-until")).toHaveTextContent("No impact while it arrives by 10/07/2025");
    expect(within(screen.getByTestId("accept-until")).getByText("our estimate")).toBeInTheDocument();
  });

  it("no 'accept until' line on a chase, or without a date", async () => {
    const base = makeDetail();
    show(makeDetail({ impact: { summary: { ...base.impact.summary, accept_until: "2025-07-10" } } }));
    await screen.findByRole("region", { name: "Proposal" });
    expect(screen.queryByTestId("accept-until")).toBeNull();
  });

  it("needs already short at as_of are their own fact, never added to the hit counts", async () => {
    const base = makeDetail();
    show(makeDetail({ impact: { summary: { ...base.impact.summary, already_short_demands: 2, already_short_qty: 7 } } }));
    expect(await screen.findByTestId("already-short")).toHaveTextContent("Already short at this date, not caused by this delay: 2 needs, 7 pcs");
    expect(screen.getByTestId("impact-counts")).toHaveTextContent("production orders hit: 2");
  });

  it("no already-short line when there is none or the engine does not separate them", async () => {
    show(makeDetail());
    await screen.findByRole("region", { name: "Proposal" });
    expect(screen.queryByTestId("already-short")).toBeNull();
  });

  it("the stock line is the API's, as given; none without a note", async () => {
    const text = "stock on hand: 8 (our estimate, balance of 16/06/2025)";
    show(makeDetail(withStock("ok", "stock on hand: 8 (our estimate, balance of 2025-06-16)", { it: "giacenza: 8", en: text })));
    expect((await screen.findByTestId("stock-line")).textContent).toBe(text);
    expect(stockLine(makeDetail({ supply: undefined }), "en")).toBeNull();
  });

  it("the tree: one column per production order, with its customer lines; late by the engine's rule", async () => {
    const links = [
      makeLink(1),
      makeLink(2, { prod_code: "PROD-TEST-1", cn: "C9", customer_slack: 6 }),
      makeLink(3, { hit: false, delay_days: 0, customer_slack: 12 }),
      makeLink(4, { cn: null, ca: null, cr: null, customer: null, customer_due: null, customer_slack: null, customer_link_source: "none" }),
    ];
    show(makeDetail(), links);
    const tree = await screen.findByRole("list", { name: "Component → production → customer" });
    const columns = within(tree).getAllByRole("listitem");
    expect(columns).toHaveLength(3); // PROD-TEST-1 (two lines), -3, -4
    expect(columns[0]).toHaveTextContent("PROD-TEST-1");
    expect(columns[0].querySelectorAll("[data-customer-node]")).toHaveLength(2);
    expect(columns[0]).toHaveAttribute("data-late", "true");
    expect(columns[1]).toHaveTextContent("Not affected");
    expect(columns[2]).toHaveTextContent("no customer line linked");
    expect(screen.getByTestId("links-count")).toHaveTextContent("links shown: 4 of 4");
    expect(document.querySelectorAll('[data-customer-line][data-late="true"]')).toHaveLength(1);
  });

  it("a long chain is drawn in steps and says n of total", async () => {
    const links = Array.from({ length: 130 }, (_, i) => makeLink(i + 1));
    show(makeDetail(), links);
    expect(await screen.findByTestId("links-count")).toHaveTextContent("links shown: 100 of 130");
    await userEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(screen.getByTestId("links-count")).toHaveTextContent("links shown: 130 of 130");
    expect(document.querySelectorAll("li[data-link]")).toHaveLength(130);
  });

  it("the customer-line counts are the server's, never a page's", async () => {
    mocked.links.mockResolvedValue({ key: KEY, items: [makeLink(1)], total: 40, customer_lines_total: 5, customer_lines_late: 3 });
    show();
    const caption = await screen.findByTestId("customer-lines-caption");
    expect(caption).toHaveTextContent("late: 3 of 5");
    expect(caption).toHaveTextContent("lines shown: 1 of 5");
  });

  it("item descriptions next to the codes", async () => {
    mocked.links.mockResolvedValue({ key: KEY, items: [makeLink(1)], total: 1, item_descriptions: { "FG-1": "Invented product" } });
    show(makeDetail({ item_descriptions: { "ITEM-1": "Invented item" } }));
    const summary = await screen.findByRole("region", { name: "Event summary" });
    expect(within(summary).getByTestId("item-description")).toHaveTextContent("Invented item");
    expect(document.querySelector("li[data-link]")).toHaveTextContent("Invented product");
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
  });

  it("the email text: only with the switch on, on the click, read-only", async () => {
    mocked.emailText.mockResolvedValue({ key: KEY, email_id: "1", body: "Invented email text" });
    show(makeDetail(), [makeLink(1)], { me: makeMe({ show_email_text: true }) });
    const box = await screen.findByTestId("email-box");
    expect(mocked.emailText).not.toHaveBeenCalled();
    await userEvent.click(within(box).getByRole("button", { name: "Show the email" }));
    expect(await screen.findByTestId("email-text")).toHaveTextContent("Invented email text");
    expect(screen.queryByRole("textbox", { name: /email/i })).toBeNull();
  });

  it("no email box while the switch is off", async () => {
    show();
    await screen.findByRole("region", { name: "Event summary" });
    expect(screen.queryByTestId("email-box")).toBeNull();
  });

  it("is in Italian with the estimate label", async () => {
    show(makeDetail(), [makeLink(1)], { lang: "it" });
    const summary = await screen.findByRole("region", { name: "Riepilogo evento" });
    expect(within(summary).getAllByText("nostra stima")).toHaveLength(2);
  });
});

describe("the opened case: draft and decisions (nothing is ever sent)", () => {
  it("link by hand: the mark, the impact, and no draft", async () => {
    show(makeDetail({ link_by_hand: true, link_confidence: "medium" }));
    expect(await screen.findByTestId("no-draft")).toHaveTextContent("No draft: check the email → PO link by hand first.");
    expect(screen.queryByRole("button", { name: "Show draft" })).toBeNull();
    expect(mocked.draft).not.toHaveBeenCalled();
  });

  it("the draft comes on the click only; copy / open log the kind and the language, never the text", async () => {
    mocked.draft.mockResolvedValue(makeDraft({ language: "it" }));
    mocked.draftUse.mockResolvedValue({ entry_id: 5, kind: "draft_copied" });
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    const box = await screen.findByRole("textbox", { name: "Draft text" });
    expect(mocked.draft).toHaveBeenCalledTimes(1);
    await userEvent.clear(box);
    await userEvent.type(box, "My own words");
    await userEvent.click(screen.getByRole("button", { name: "Copy draft" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Draft copied"));
    expect(session.copy).toHaveBeenCalledWith("Test subject\n\nMy own words");
    await userEvent.click(screen.getByRole("button", { name: "Open in mail app" }));
    expect(session.openMail).toHaveBeenCalledWith("Test subject", "My own words");
    expect(JSON.stringify(mocked.draftUse.mock.calls)).not.toContain("My own words");
  });

  it("the draft is in the page language and a new one comes when the page switches EN / IT", async () => {
    mocked.draft.mockImplementation(async (_day, _key, _mode, lang) => makeDraft({ language: lang, body: `Body ${lang}` }));
    const { rerender } = show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    expect(await screen.findByDisplayValue("Body en")).toBeInTheDocument();
    expect(mocked.draft).toHaveBeenLastCalledWith(DAY, KEY, "announced", "en");
    rerender(page({ lang: "it" }));
    expect(await screen.findByDisplayValue("Body it")).toBeInTheDocument();
    expect(mocked.draft).toHaveBeenLastCalledWith(DAY, KEY, "announced", "it");
    expect(mocked.draft).toHaveBeenCalledTimes(2);
  });

  it("Mark as sent records the planner's decision (accept) only, and the case moves to Waiting", async () => {
    mocked.draft.mockResolvedValue(makeDraft());
    mocked.decide.mockResolvedValue({ entry_id: 9, logged_at: "2025-06-16T10:00:00Z" });
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Show draft" }));
    mocked.dayDecisions.mockResolvedValue(makeDecided([KEY, "accept"]));
    await userEvent.click(await screen.findByRole("button", { name: "Mark as sent" }));
    await waitFor(() => expect(mocked.decide).toHaveBeenCalledTimes(1));
    expect(mocked.decide).toHaveBeenCalledWith(DAY, KEY, "announced", { planner_action: "accept", event_key: "ek-1", reason: "" });
    expect(notify).toHaveBeenCalledWith(expect.stringContaining("Nothing was sent by the tool"));
    await waitFor(() => expect(screen.getByRole("tab", { name: /Waiting/ })).toHaveAttribute("aria-selected", "true"));
    expect(mocked.draftUse).not.toHaveBeenCalled();
  });

  it("Mark as resolved asks first, needs a reason, then records a rejection", async () => {
    mocked.decide.mockResolvedValue({ entry_id: 9, logged_at: "2025-06-16T10:00:00Z" });
    mocked.links.mockResolvedValue({ key: KEY, items: [makeLink(1)], total: 1, customer_lines_total: 2, customer_lines_late: 1 });
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Mark as resolved" }));
    const dialog = screen.getByRole("alertdialog", { name: "Resolve an Urgent case?" });
    expect(dialog).toHaveTextContent("late: 1 of 2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Yes, close it" }));
    expect(mocked.decide).not.toHaveBeenCalled();
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Give a reason");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "settled by phone");
    await userEvent.click(within(dialog).getByRole("button", { name: "Yes, close it" }));
    await waitFor(() => expect(mocked.decide).toHaveBeenCalledWith(DAY, KEY, "announced", { planner_action: "reject", event_key: "ek-1", reason: "settled by phone" }));
  });

  it("no impact found: never shown as accepted, one click records it, a draft asks for the date in writing", async () => {
    const base = makeDetail();
    mocked.decide.mockResolvedValue({ entry_id: 9, logged_at: "2025-06-16T10:00:00Z" });
    show(makeDetail({ proposal: { ...base.proposal, action: "accept", urgency: "Low" } }), [makeLink(1)], {}, [makeCard(1, { action: "accept", urgency: "Low" })]);
    expect((await screen.findAllByText("No impact found — keep monitoring")).length).toBeGreaterThan(0);
    await userEvent.click(await screen.findByRole("button", { name: "Record: no impact found · keep monitoring" }));
    await waitFor(() => expect(mocked.decide).toHaveBeenCalledWith(DAY, KEY, "announced", { planner_action: "accept", event_key: "ek-1", reason: "" }));
    expect(screen.queryByText(/^Accept/)).toBeNull();
  });

  it("a role that cannot act: no draft, no decision buttons", async () => {
    show(makeDetail(), [makeLink(1)], { me: makeMe({ capabilities: ["export"] }) });
    await screen.findByRole("region", { name: "Proposal" });
    expect(screen.queryByRole("button", { name: "Show draft" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark as resolved" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByText("Your role cannot record decisions.")).toBeInTheDocument();
  });

  it("accept / edit / reject: one audit row each, a reason for edit and reject, the log shows it", async () => {
    mocked.decide.mockResolvedValue({ entry_id: 9, logged_at: "2025-06-16T10:00:00Z" });
    mocked.decisions.mockResolvedValueOnce({ key: KEY, items: [] }).mockResolvedValue({ key: KEY, items: [makeDecision(9, { planner_action: "reject", reason: "wrong line", sim_id: "sim-1" })] });
    show();
    expect(await screen.findByText("No decision yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByText("Give a reason for an edit or a rejection.")).toBeInTheDocument();
    expect(mocked.decide).not.toHaveBeenCalled();
    const decision = screen.getByRole("region", { name: "Proposal" });
    await userEvent.type(within(decision).getAllByRole("textbox", { name: /Reason/ })[0], " wrong line ");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(mocked.decide).toHaveBeenCalledTimes(1));
    expect(mocked.decide.mock.calls[0][3]).toEqual({ planner_action: "reject", event_key: "ek-1", reason: "wrong line" });
    await waitFor(() => expect(document.querySelectorAll("li[data-decision]")).toHaveLength(1));
    expect(document.querySelector("li[data-decision]")).toHaveTextContent("simulation sim-1");
  });

  it("409: the data changed, with a reload that reads the case again", async () => {
    mocked.decide.mockRejectedValue(new ApiError("changed", 409));
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/The data changed since this page was loaded/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(mocked.event).toHaveBeenCalledTimes(2));
  });

  it("has the assistant on the case, which asks nothing until a click", async () => {
    show();
    expect(await screen.findByRole("button", { name: "Open the Airone assistant" })).toBeInTheDocument();
    expect(mocked.ask).not.toHaveBeenCalled();
  });
});
