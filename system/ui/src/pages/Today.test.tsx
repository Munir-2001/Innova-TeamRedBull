import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { EventCard } from "../api/types";
import { DAY, makeCard, makeEvents, makeMe } from "../test/fixtures";
import { Today } from "./Today";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ROUTE = { page: "today", asOf: DAY, mode: "announced" } as const;

function show(over: Partial<Parameters<typeof Today>[0]> = {}) {
  return render(<Today me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} {...over} />);
}

const rows = () => document.querySelectorAll("a[data-row]");

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Today: one row per item of the engine, with its marks", () => {
  it.each<[string, Partial<EventCard>, { source: string; estimate: boolean; byHand: boolean }]>([
    ["announced", { source: "announced" }, { source: "Announced", estimate: false, byHand: false }],
    ["predicted", { source: "predicted", key: "predicted-1", estimated: true, p_late: 0.8 }, { source: "Predicted", estimate: true, byHand: false }],
    ["link by hand", { link_by_hand: true }, { source: "Announced", estimate: false, byHand: true }],
    ["estimated", { estimated: true }, { source: "Announced", estimate: true, byHand: false }],
  ])("%s", async (_name, over, expected) => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1, over)]));
    show();
    const row = await screen.findByRole("link", { name: /SUP-1/ });
    expect(row).toHaveTextContent(expected.source);
    expect(within(row).queryAllByText("our estimate")).toHaveLength(expected.estimate ? 1 : 0);
    expect(within(row).queryAllByText("check the link by hand")).toHaveLength(expected.byHand ? 1 : 0);
    expect(row).toHaveTextContent("Urgency: High");
    expect(row).toHaveTextContent("reason 1");
    expect(row).toHaveAttribute("href", `#/events/${over.key ?? "announced-1"}?as_of=${DAY}`);
  });

  it("asks the engine once for the day and keeps its order", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(3), makeCard(1), makeCard(2)]));
    const view = show();
    await screen.findByRole("link", { name: /SUP-3/ });
    view.rerender(<Today me={makeMe()} lang="it" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
    expect(mocked.events).toHaveBeenCalledTimes(1);
    expect(mocked.events).toHaveBeenCalledWith(DAY, "announced");
    expect([...rows()].map((r) => r.getAttribute("data-row"))).toEqual(["announced-3", "announced-1", "announced-2"]);
    expect(mocked.draft).not.toHaveBeenCalled();
  });

  it("the tabs are the engine's groups; the counts per urgency come from the summary", async () => {
    mocked.events.mockResolvedValue(
      makeEvents([
        makeCard(1, { group: "late", urgency: "High" }),
        makeCard(2, { group: "late", urgency: "Medium" }),
        makeCard(3, { group: "confirmed", urgency: "Low" }),
        makeCard(4, { group: "open_question", urgency: "Low", link_by_hand: true }),
      ]),
    );
    show();
    const tabs = await screen.findByRole("tablist", { name: "Planner groups" });
    expect(within(tabs).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Late2", "Confirmed1", "Open question1"]);
    expect(rows()).toHaveLength(2);
    await userEvent.click(within(tabs).getByRole("tab", { name: /Open question/ }));
    expect(rows()).toHaveLength(1);
    expect(screen.getByRole("link", { name: /SUP-4/ })).toHaveTextContent("check the link by hand");
    const counts = screen.getByRole("list", { name: "Items by urgency" });
    expect(within(counts).getAllByRole("listitem").map((li) => li.textContent?.replace(/\s+/g, " "))).toEqual([
      "Urgency: High 1",
      "Urgency: Medium 1",
      "Urgency: Low 2",
    ]);
  });

  it("opens on the first group that has items", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1, { group: "confirmed" })]));
    show();
    expect(await screen.findByRole("tab", { name: /Confirmed/ })).toHaveAttribute("aria-selected", "true");
    expect(rows()).toHaveLength(1);
  });

  it("an empty day says so and offers the last complete day", async () => {
    mocked.events.mockResolvedValue(makeEvents([]));
    show({ me: makeMe({ last_complete_day: "2025-06-13" }) });
    expect(await screen.findByTestId("empty-day")).toHaveTextContent("No delay items on 16/06/2025.");
    expect(screen.getByRole("link", { name: "Go to 13/06/2025" })).toHaveAttribute("href", "#/?as_of=2025-06-13");
  });

  it("a truncated list says n of total", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2)], { announced: 5, predicted: 40, by_group: { late: 45, confirmed: 0, open_question: 0 } }));
    show();
    expect(await screen.findByTestId("shown-count")).toHaveTextContent("2 items · 2 of 45");
    expect(screen.getByRole("tab", { name: /Late/ })).toHaveTextContent("2 of 45");
  });

  it("planner scoping is said on the page", async () => {
    mocked.events.mockResolvedValue({ ...makeEvents([makeCard(1)]), scope: { suppliers: 3, buyer_codes: 0 } });
    show();
    expect(await screen.findByText("Limited to the suppliers assigned to you.")).toBeInTheDocument();
  });

  it("is busy while loading", () => {
    mocked.events.mockReturnValue(new Promise(() => {}));
    show();
    expect(screen.getByRole("status")).toHaveAttribute("aria-busy", "true");
  });

  it.each([
    ["after_data", 422, "This day is after the data. Pick a day up to 30/12/2025.", "Go to 30/12/2025"],
    ["data_unavailable", 503, "The data is not available right now.", "Try again"],
    ["timeout", 504, "The answer took too long.", "Try again"],
    ["forbidden", 403, "Your role may not do this.", null],
  ] as const)("%s shows its message, never an empty list", async (code, status, text, action) => {
    mocked.events.mockRejectedValue(new ApiError(code, status));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByTestId("empty-day")).toBeNull();
    if (action) expect(screen.getByText(action)).toBeInTheDocument();
  });

  it("a retry asks again", async () => {
    mocked.events.mockRejectedValueOnce(new ApiError("timeout", 504)).mockResolvedValue(makeEvents([makeCard(1)]));
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /SUP-1/ })).toBeInTheDocument();
    expect(mocked.events).toHaveBeenCalledTimes(2);
  });

  it("is in Italian by default wording", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1, { estimated: true })]));
    show({ lang: "it" });
    const row = await screen.findByRole("link", { name: /SUP-1/ });
    expect(row).toHaveTextContent("nostra stima");
    expect(row).toHaveTextContent("motivo 1");
    expect(row).toHaveTextContent("Urgenza: Alta");
  });
});
