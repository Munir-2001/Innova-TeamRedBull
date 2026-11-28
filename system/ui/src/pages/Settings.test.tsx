import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { AdminUsers } from "../api/engine";
import { CONNECTIONS, DAY, makeMe } from "../test/fixtures";
import { Settings, entries, invalid, roleLabel } from "./Settings";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ROUTE = { page: "settings", asOf: DAY, mode: "announced" } as const;
const notify = vi.fn();

const USERS: AdminUsers = {
  role_model: "v2",
  scoping: true,
  users: [
    { id: 1, display_name: "Test Admin", email: "admin@test.example", role: "admin", scoped: false, suppliers: [], buyer_codes: [] },
    { id: 2, display_name: "Test Buyer", email: "buyer@test.example", role: "buyer", scoped: true, suppliers: ["10000001"], buyer_codes: [] },
  ],
  supplier_accounts: ["10000001", "10000002"],
  buyer_codes: ["B1"],
};

function show() {
  return render(<Settings me={makeMe({ role: "admin", screens: ["today", "orders", "event", "customers", "settings"] })} lang="en" asOf={DAY} mode="announced" route={ROUTE} notify={notify} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  notify.mockReset();
  mocked.connections.mockResolvedValue(CONNECTIONS); // the Connections section below the users
});

describe("Settings: users, roles and supplier assignments", () => {
  it("lists every user with the role; only a scoped role has an assignment", async () => {
    mocked.users.mockResolvedValue(USERS);
    show();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("Test Admin");
    expect(rows[0]).toHaveTextContent("sees every supplier");
    expect(rows[1]).toHaveTextContent("buyer");
    expect(within(rows[1]).getByTestId("assigned")).toHaveTextContent("1 suppliers, 0 buyer codes");
    expect(screen.getByTestId("scoping-state")).toHaveTextContent("Planner scoping is on");
  });

  it("saves an assignment, one account per line, and shows the saved counts", async () => {
    mocked.users.mockResolvedValue(USERS);
    mocked.assign.mockResolvedValue({ ...USERS.users[1], suppliers: ["10000001", "10000002"], buyer_codes: ["B1"] });
    show();
    await userEvent.click(await screen.findByText("Edit the assignment of Test Buyer"));
    const accounts = screen.getByLabelText("Supplier accounts (8 digits, one per line)");
    await userEvent.clear(accounts);
    await userEvent.type(accounts, "10000001{enter}10000002{enter}10000002");
    await userEvent.type(screen.getByLabelText("Buyer codes (one per line)"), "B1");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Assignment saved"));
    expect(mocked.assign).toHaveBeenCalledWith(2, { suppliers: ["10000001", "10000002"], buyer_codes: ["B1"] });
    expect(screen.getByTestId("assigned")).toHaveTextContent("2 suppliers, 1 buyer codes");
  });

  it("a malformed account is caught before the server is asked", async () => {
    mocked.users.mockResolvedValue(USERS);
    show();
    await userEvent.click(await screen.findByText("Edit the assignment of Test Buyer"));
    await userEvent.type(screen.getByLabelText("Supplier accounts (8 digits, one per line)"), "{enter}123");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not valid: 123");
    expect(mocked.assign).not.toHaveBeenCalled();
  });

  it("a server refusal is shown", async () => {
    mocked.users.mockRejectedValue(new ApiError("forbidden", 403));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role may not do this.");
  });

  it("helpers", () => {
    expect(entries("a, b\nb  c")).toEqual(["a", "b", "c"]);
    expect(invalid(["12345678", "1234"], /^\d{8}$/)).toEqual(["1234"]);
    expect(roleLabel("mrp_controller", "en")).toBe("MRP controller");
    expect(roleLabel("other", "it")).toBe("other");
  });
});

describe("Settings: roles", () => {
  it("changes a role through the server, then shows the saved role", async () => {
    mocked.users.mockResolvedValue(USERS);
    mocked.setRole.mockResolvedValue({ ...USERS.users[1], role: "sales", scoped: false });
    show();
    const select = await screen.findByLabelText("Change the role of Test Buyer");
    expect(within(select).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["buyer", "mrp_controller", "sales", "admin"]);
    await userEvent.selectOptions(select, "sales");
    await userEvent.click(within(select.closest(".role-edit") as HTMLElement).getByRole("button", { name: "Save role" }));
    expect(mocked.setRole).toHaveBeenCalledWith(2, "sales");
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Role saved"));
    const row = screen.getByLabelText("Change the role of Test Buyer").closest("tr") as HTMLElement;
    expect(row).toHaveTextContent("sees every supplier"); // sales is not a scoped role
  });

  it("the server refuses the admin's own role: says so", async () => {
    mocked.users.mockResolvedValue(USERS);
    mocked.setRole.mockRejectedValue(new ApiError("changed", 409));
    show();
    const select = await screen.findByLabelText("Change the role of Test Admin");
    await userEvent.selectOptions(select, "buyer");
    await userEvent.click(within(select.closest(".role-edit") as HTMLElement).getByRole("button", { name: "Save role" }));
    expect(await screen.findByText("You cannot change your own role.")).toBeInTheDocument();
  });

  it("the legacy model offers the legacy roles", async () => {
    mocked.users.mockResolvedValue({ ...USERS, role_model: "legacy", users: [{ ...USERS.users[0], role: "admin" }, { ...USERS.users[1], role: "planner" }] });
    show();
    const select = await screen.findByLabelText("Change the role of Test Buyer");
    expect(within(select).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["planner", "controller", "admin"]);
  });
});
