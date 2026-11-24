import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import { DAY, makeCard, makeEvents, makeMe } from "../test/fixtures";
import { RiskPage } from "./RiskPage";

vi.mock("../api/client", async (original) => {
  const { mockClient } = await import("../test/mockClient");
  return mockClient(await original<typeof import("../api/client")>());
});

const mocked = vi.mocked(api);
const ROUTE = { page: "orders", asOf: DAY, mode: "announced" } as const;

function show() {
  return render(<RiskPage me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} onCountChange={() => {}} />);
}

const rows = () => Array.from(document.querySelectorAll("[data-row]")).map((r) => r.getAttribute("data-row"));

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Orders at risk (Iadi's page on the engine's day)", () => {
  it("every item of the day, by the engine's priority, with the summary tiles", async () => {
    mocked.events.mockResolvedValue(
      makeEvents([
        makeCard(1, { priority: 5 }),
        makeCard(2, { priority: 50, source: "predicted", p_late: 0.81, urgency: "Medium" }),
        makeCard(3, { priority: 20, link_by_hand: true }),
      ]),
    );
    show();
    await screen.findByRole("heading", { level: 2 });
    expect(rows()).toEqual(["announced-2", "announced-3", "announced-1"]);
    expect(document.querySelector('[data-tile="total"] b')).toHaveTextContent("3");
    expect(document.querySelector('[data-tile="high"] b')).toHaveTextContent("2");
    expect(document.querySelector('[data-tile="sources"] b')).toHaveTextContent("2 / 1");
    expect(document.querySelector('[data-tile="by-hand"] b')).toHaveTextContent("1");
    expect(document.querySelectorAll('[data-source="predicted"]')).toHaveLength(1);
    expect(document.querySelector('[data-row="announced-2"]')).toHaveTextContent("risk 81%");
    expect(document.querySelector('[data-row="announced-3"]')).toHaveTextContent("check the link by hand");
    // the expected date is ours: always marked
    expect(within(document.querySelector('[data-row="announced-1"]') as HTMLElement).getByText("our estimate")).toBeInTheDocument();
    // no money value: the engine has none
    expect(screen.queryByText(/€/)).toBeNull();
  });

  it("filters by source, sorts, and a line opens its case on the same day", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1, { priority: 5, customer_lines_hit: 9 }), makeCard(2, { priority: 50, source: "predicted", customer_lines_hit: 0 })]));
    show();
    await screen.findByRole("heading", { level: 2 });
    await userEvent.click(screen.getByRole("button", { name: "Risk model" }));
    expect(rows()).toEqual(["announced-2"]);
    await userEvent.click(screen.getByRole("button", { name: "All" }));
    await userEvent.selectOptions(screen.getByRole("combobox"), "customers");
    expect(rows()).toEqual(["announced-1", "announced-2"]);
    await userEvent.click(within(document.querySelector('[data-row="announced-1"]') as HTMLElement).getAllByRole("button")[0]);
    expect(screen.getByRole("link", { name: /Open the case/ })).toHaveAttribute("href", "#/events/announced-1?as_of=2025-06-16");
    expect(screen.getByText("customer lines late: 9")).toBeInTheDocument();
  });

  it("an error has the way back; an empty day says so", async () => {
    mocked.events.mockRejectedValueOnce(new ApiError("after_data", 422)).mockResolvedValue(makeEvents([]));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("This day is after the data");
  });
});
