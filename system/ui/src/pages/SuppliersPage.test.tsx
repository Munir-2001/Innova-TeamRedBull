import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../api/client";
import { DAY, makeCard, makeEvents, makeMe, makeSupplierRow } from "../test/fixtures";
import { SuppliersPage } from "./SuppliersPage";

vi.mock("../api/client", async (original) => {
  const { mockClient } = await import("../test/mockClient");
  return mockClient(await original<typeof import("../api/client")>());
});

const mocked = vi.mocked(api);

function show(key?: string) {
  const route = { page: "suppliers", key, asOf: DAY, mode: "announced" } as const;
  return render(<SuppliersPage me={makeMe()} lang="en" asOf={DAY} mode="announced" route={route} notify={() => {}} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("Supplier analysis (Iadi's leaderboard on the engine's numbers)", () => {
  it("ranks the scored suppliers, puts the unscored last, and draws no field without data", async () => {
    mocked.suppliers.mockResolvedValue({
      as_of: DAY,
      total: 4,
      items: [makeSupplierRow(5), makeSupplierRow(1), makeSupplierRow(3), makeSupplierRow(9, { score: null, on_time_share: null })],
    });
    show();
    const board = await screen.findByText("Supplier leaderboard");
    expect(mocked.suppliers).toHaveBeenCalledWith(DAY);
    const order = Array.from(document.querySelectorAll("a[data-supplier]")).map((a) => a.getAttribute("data-supplier"));
    expect(order).toEqual(["SUP-1", "SUP-3", "SUP-5", "SUP-9"]);
    expect(document.querySelector('a[data-supplier="SUP-9"]')).toHaveTextContent("too few");
    expect(screen.getByRole("region", { name: "Best on-time share" })).toBeInTheDocument();
    expect(board).toBeInTheDocument();
    for (const absent of [/CONFIRMATIONS OK/, /REPLIES IN/, /€/, /12 MONTHS/]) expect(screen.queryByText(absent)).toBeNull();
    expect(document.querySelector('a[data-supplier="SUP-1"]')).toHaveAttribute("href", "#/suppliers/SUP-1?as_of=2025-06-16");
  });

  it("the profile shows the engine's reason, items and the day's delays of the supplier", async () => {
    mocked.suppliers.mockResolvedValue({ as_of: DAY, total: 1, items: [makeSupplierRow(1)] });
    mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2)]));
    show("SUP-1");
    const drawer = await screen.findByRole("dialog", { name: "SUP-1" });
    expect(drawer).toHaveTextContent("reason 1");
    expect(drawer).toHaveTextContent("ITEM-1");
    const delays = await within(drawer).findByRole("link", { name: /PO-TEST-1/ });
    expect(delays).toHaveAttribute("href", "#/events/announced-1?as_of=2025-06-16");
    expect(within(drawer).queryByRole("link", { name: /PO-TEST-2/ })).toBeNull(); // another supplier's
    expect(within(drawer).getByRole("link", { name: "Close" })).toHaveAttribute("href", "#/suppliers?as_of=2025-06-16");
    // no company, contact or spend data is shown: there is none
    for (const absent of [/Contacts/, /Spend/, /Incoterms/]) expect(within(drawer).queryByText(absent)).toBeNull();
  });
});
