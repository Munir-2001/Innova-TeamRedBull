import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import { DAY, makeCard, makeEvents, makeMe } from "../test/fixtures";
import { OrdersAtRisk } from "./OrdersAtRisk";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ROUTE = { page: "orders", asOf: DAY, mode: "announced" } as const;

function show() {
  return render(<OrdersAtRisk me={makeMe()} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
}

const tile = (id: string) => document.querySelector(`[data-tile="${id}"] b`)?.textContent;

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Orders at risk: the day's items by the engine's priority", () => {
  it("one row per item, highest priority first, from the events call only", async () => {
    mocked.events.mockResolvedValue(
      makeEvents([
        makeCard(1, { priority: 3 }),
        makeCard(2, { priority: 40, source: "predicted", key: "predicted-2", estimated: true, p_late: 0.8 }),
        makeCard(3, { priority: 12, link_by_hand: true }),
      ]),
    );
    show();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.getAttribute("data-row"))).toEqual(["predicted-2", "announced-3", "announced-1"]);
    expect(within(table).getAllByRole("columnheader").map((h) => h.getAttribute("scope"))).toEqual(Array(7).fill("col"));
    expect(within(table).getAllByRole("rowheader")).toHaveLength(3);
    expect(within(table).getByRole("columnheader", { name: /Expected arrival/ })).toHaveTextContent("our estimate");
    expect(rows[0]).toHaveTextContent("Predicted");
    expect(rows[0]).toHaveTextContent("risk 80%");
    expect(rows[0]).toHaveTextContent("Urgency: High");
    expect(rows[1]).toHaveTextContent("check the link by hand");
    expect(within(rows[2]).getByRole("link", { name: "PO-TEST-1" })).toHaveAttribute("href", `#/events/announced-1?as_of=${DAY}`);
    expect(mocked.events).toHaveBeenCalledTimes(1);
    expect(mocked.events).toHaveBeenCalledWith(DAY, "announced");
  });

  it("the tiles are the summary's counts: announced + predicted = the total", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2, { source: "predicted", key: "predicted-2" }), makeCard(3, { link_by_hand: true })]));
    show();
    await screen.findByRole("table");
    expect([tile("total"), tile("announced"), tile("predicted"), tile("by-hand")]).toEqual(["3", "2", "1", "1"]);
  });

  it("a truncated list says n of total", async () => {
    mocked.events.mockResolvedValue(makeEvents([makeCard(1)], { announced: 5, predicted: 40 }));
    show();
    expect(await screen.findByTestId("shown-count")).toHaveTextContent("1 of 45");
    expect(tile("total")).toBe("45");
  });

  it("an empty day has no table and offers the last complete day", async () => {
    mocked.events.mockResolvedValue(makeEvents([]));
    show();
    expect(await screen.findByTestId("empty-day")).toHaveTextContent("No delay items on 16/06/2025.");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("link", { name: "Go to 30/12/2025" })).toHaveAttribute("href", "#/orders?as_of=2025-12-30");
  });

  it.each([
    ["after_data", 422, "This day is after the data"],
    ["data_unavailable", 503, "The data is not available right now."],
  ] as const)("%s shows its message", async (code, status, text) => {
    mocked.events.mockRejectedValue(new ApiError(code, status));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByRole("table")).toBeNull();
  });
});
