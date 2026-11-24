import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { CustomerLine } from "../api/engine";
import { DAY, makeMe } from "../test/fixtures";
import { Customers, lineCode } from "./Customers";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ROUTE = { page: "customers", asOf: DAY, mode: "announced" } as const;

function line(n: number, over: Partial<CustomerLine> = {}): CustomerLine {
  return {
    ca: "2025",
    cn: `CL-TEST-${n}`,
    cr: "1",
    customer: `CUST-${n}`,
    customer_due: "2025-07-10",
    new_completion: "2025-07-14",
    worst_slack: -4,
    late: true,
    confidence: "high",
    estimated: false,
    link_by_hand: false,
    links: 2,
    items: [
      { key: `announced-${n}`, event_key: `ek-${n}`, source: "announced", order_code: `PO-TEST-${n}`, supplier: `SUP-${n}`, urgency: "High", late: true, estimated: false, link_by_hand: false },
    ],
    ...over,
  };
}

function show(me = makeMe()) {
  return render(<Customers me={me} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={() => {}} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Customer deliveries: the engine's links by customer line, read-only", () => {
  it("one row per line in the server's order, with the estimate labels and the counts", async () => {
    mocked.customers.mockResolvedValue({
      as_of: DAY,
      mode: "announced",
      total: 2,
      late: 1,
      items: [line(1), line(2, { late: false, worst_slack: 6, link_by_hand: true, confidence: "medium" })],
    });
    show();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.getAttribute("data-row"))).toEqual(["2025 / CL-TEST-1 / 1", "2025 / CL-TEST-2 / 1"]);
    expect(rows[0]).toHaveTextContent("Late");
    expect(rows[0]).toHaveTextContent("margin -4 days");
    expect(rows[1]).toHaveTextContent("On time");
    expect(rows[1]).toHaveTextContent("check the link by hand");
    expect(rows[1]).toHaveTextContent("confidence medium");
    expect(within(table).getByRole("columnheader", { name: /Expected completion/ })).toHaveTextContent("our estimate");
    expect(within(table).getByRole("columnheader", { name: /Margin/ })).toHaveTextContent("our estimate");
    expect(document.querySelector('[data-tile="late"] b')?.textContent).toBe("1");
    expect(document.querySelector('[data-tile="by-hand"] b')?.textContent).toBe("1");
    expect(screen.getByTestId("read-only")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull(); // nothing to decide here
    expect(mocked.customers).toHaveBeenCalledWith(DAY, "announced");
    expect(mocked.events).not.toHaveBeenCalled();
  });

  it("a planner opens the delay behind a line; sales sees which one it is", async () => {
    const data = { as_of: DAY, mode: "announced" as const, total: 1, late: 1, items: [line(1)] };
    mocked.customers.mockResolvedValue(data);
    const { unmount } = show();
    expect(await screen.findByRole("link", { name: "PO-TEST-1" })).toHaveAttribute("href", `#/events/announced-1?as_of=${DAY}`);
    unmount();
    show(makeMe({ role: "sales", screens: ["customers"] }));
    expect(await screen.findByText("PO-TEST-1")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "PO-TEST-1" })).toBeNull();
  });

  it("an empty day offers the last complete day", async () => {
    mocked.customers.mockResolvedValue({ as_of: DAY, mode: "announced", total: 0, late: 0, items: [] });
    show();
    expect(await screen.findByTestId("empty-day")).toHaveTextContent("No customer line is reached on 16/06/2025.");
    expect(screen.getByRole("link", { name: "Go to 30/12/2025" })).toBeInTheDocument();
  });

  it("a refusal is shown as such", async () => {
    mocked.customers.mockRejectedValue(new ApiError("forbidden", 403));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role may not do this.");
  });

  it("the line code joins the engine's three parts", () => {
    expect(lineCode({ ca: null, cn: "9", cr: "2" })).toBe("— / 9 / 2");
  });
});
