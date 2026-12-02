import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { ApiError, api } from "./api/client";
import type { EventCard, MeWithoutData } from "./api/engine";
import { loadNavCollapsed, saveNavCollapsed } from "./api/prefs";
import { session } from "./api/session";
import { CONNECTIONS, makeCard, makeDecided, makeEvents, makeMe } from "./test/fixtures";

vi.mock("./api/client", async (original) => {
  const { mockClient } = await import("./test/mockClient");
  return mockClient(await original<typeof import("./api/client")>());
});

const mocked = vi.mocked(api);

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  mocked.events.mockReturnValue(new Promise(() => {}));
  mocked.dayDecisions.mockReturnValue(new Promise(() => {}));
  mocked.sim.mockReturnValue(new Promise(() => {}));
  vi.spyOn(session, "goToLogin").mockImplementation(() => {});
});

describe("the shell", () => {
  it("asks who is signed in first: no data call before the answer", () => {
    mocked.me.mockReturnValue(new Promise(() => {}));
    render(<App />);
    expect(screen.getByText("Caricamento…").closest('[aria-busy="true"]')).not.toBeNull();
    expect(mocked.me).toHaveBeenCalledTimes(1);
    expect(mocked.events).not.toHaveBeenCalled();
    // Italian until the server says otherwise
    expect(screen.getByRole("navigation", { name: "Principale" })).toBeInTheDocument();
  });

  it("opens on the server's day (never the browser clock), limited to the data", async () => {
    mocked.me.mockResolvedValue(makeMe({ default_as_of: "2025-12-30", max_as_of: "2025-12-31" }));
    render(<App />);
    const picker = await screen.findByLabelText("Day");
    expect(picker).toHaveValue("2025-12-30");
    expect(picker).toHaveAttribute("max", "2025-12-31");
  });

  it("a day in the link wins over the default", async () => {
    window.location.hash = "#/?as_of=2025-03-04";
    mocked.me.mockResolvedValue(makeMe());
    render(<App />);
    expect(await screen.findByLabelText("Day")).toHaveValue("2025-03-04");
  });

  it.each([
    [{ synthetic: false }, /^Replay on the data export of 31\/12\/2025\. Every computed date and number is our estimate\.$/],
    [{ synthetic: true }, /^Generated test data/],
    [{ synthetic: false, sim: { id: "sim-1", day: "2025-03-04" } }, /^Simulation sim-1: the simulated day is 04\/03\/2025\.$/],
  ])("says what the data is: %j", async (over, text) => {
    mocked.me.mockResolvedValue(makeMe(over));
    render(<App />);
    expect(await screen.findByRole("note")).toHaveTextContent(text);
  });

  it.each([
    [{ age_workdays: 0, stale_feeds: [], stale: false }, null],
    [{ age_workdays: 3, stale_feeds: [], stale: true }, /^The data may be out of date: the last export is of 31\/12\/2025, 3 working days ago\.$/],
    [{ age_workdays: 0, stale_feeds: ["mrp_pegging", "stock_projection"], stale: true }, /0 working days ago\. Late feeds: mrp_pegging, stock_projection\.$/],
  ])("live data says when it was updated, and warns when it is stale: %j", async (fresh, warning) => {
    const live = { updated_at: "2025-12-31T05:10:00+00:00", ...fresh };
    mocked.me.mockResolvedValue(makeMe({ synthetic: false, mode: "live", live }));
    render(<App />);
    expect(await screen.findByRole("note")).toHaveTextContent(/^Live data, updated 31\/12\/2025 at 06:10\.$/);
    if (warning) expect(screen.getByRole("alert")).toHaveTextContent(warning);
    else expect(screen.queryByRole("alert")).toBeNull();
  });

  it("live data in Italian", async () => {
    const live = { updated_at: "2025-12-31T05:10:00+00:00", age_workdays: 2, stale_feeds: [], stale: true };
    mocked.me.mockResolvedValue(makeMe({ synthetic: false, mode: "live", live, locale: "it" }));
    render(<App />);
    expect(await screen.findByRole("note")).toHaveTextContent("Dati live, aggiornati il 31/12/2025 alle 06:10.");
    expect(screen.getByRole("alert")).toHaveTextContent("l’ultimo export è del 31/12/2025, 2 giorni lavorativi fa.");
  });

  it("test data stays test data with live mode on", async () => {
    mocked.me.mockResolvedValue(makeMe({ synthetic: true, mode: "live", live: { updated_at: "2025-12-31T05:10:00+00:00", age_workdays: 9, stale_feeds: [], stale: true } }));
    render(<App />);
    expect(await screen.findByRole("note")).toHaveTextContent(/^Generated test data/);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    [["today", "orders", "event", "suppliers", "customers"], ["Supplier follow-up", "Orders at risk", "Supplier analysis", "Customer deliveries"]],
    [["today", "orders", "event"], ["Supplier follow-up", "Orders at risk"]],
    [["today", "orders", "event", "suppliers", "customers", "settings"], ["Supplier follow-up", "Orders at risk", "Supplier analysis", "Customer deliveries", "Settings"]],
    [["customers"], ["Customer deliveries"]],
    [["today", "orders", "event", "suppliers", "confirmations", "customers"], ["Supplier follow-up", "Orders at risk", "Supplier analysis", "Confirmations", "Customer deliveries"]],
  ] as const)("navigation by the server's screens %j", async (screens, labels) => {
    window.location.hash = "#/customers";
    mocked.me.mockResolvedValue(makeMe({ screens: [...screens] }));
    mocked.customers.mockReturnValue(new Promise(() => {}));
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByLabelText("Day");
    expect(Array.from(nav.querySelectorAll("a b")).map((b) => b.textContent)).toEqual([...labels]);
  });

  it("sales opens on Customer deliveries, never on Today", async () => {
    mocked.me.mockResolvedValue(makeMe({ role: "sales", capabilities: ["export", "view_customers"], screens: ["customers"] }));
    mocked.customers.mockReturnValue(new Promise(() => {}));
    render(<App />);
    await waitFor(() => expect(window.location.hash).toBe("#/customers"));
    expect(mocked.events).not.toHaveBeenCalled();
  });

  it("a screen the role may not open says so, with a way to its own", async () => {
    window.location.hash = "#/orders?as_of=2025-03-04";
    mocked.me.mockResolvedValue(makeMe({ role: "sales", screens: ["customers"] }));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role may not do this.");
    expect(screen.getByRole("link", { name: "Go to your start page" })).toHaveAttribute("href", "#/customers?as_of=2025-03-04");
    expect(mocked.events).not.toHaveBeenCalled();
  });

  it("signs out through the server, then opens the login", async () => {
    mocked.me.mockResolvedValue(makeMe());
    mocked.signOut.mockResolvedValue({ ok: true });
    const goToSignIn = vi.spyOn(session, "goToSignIn").mockImplementation(() => {});
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(goToSignIn).toHaveBeenCalledTimes(1));
    expect(mocked.signOut).toHaveBeenCalledTimes(1);
  });

  it("no demo controls in the live app: no Time pass, no Reset, no notifications bell", async () => {
    mocked.me.mockResolvedValue(makeMe());
    render(<App />);
    await screen.findByLabelText("Day");
    for (const name of [/Time pass/i, /Reset demo/i, /Notifications/i]) expect(screen.queryByRole("button", { name })).toBeNull();
  });

  it("text size and theme are the viewer's choices (Iadi's top bar)", async () => {
    mocked.me.mockResolvedValue(makeMe());
    const { container } = render(<App />);
    await screen.findByLabelText("Day");
    await userEvent.click(screen.getByRole("button", { name: "Use dark mode" }));
    expect(container.querySelector(".application")).toHaveClass("theme-dark");
    await userEvent.click(screen.getByRole("button", { name: "Bigger text" }));
    expect(screen.getByRole("group", { name: "Text size" })).toHaveTextContent("140%");
  });

  it("shows the role", async () => {
    mocked.me.mockResolvedValue(makeMe({ role: "buyer" }));
    render(<App />);
    expect(await screen.findByTestId("current-role")).toHaveTextContent("buyer");
  });

  it("takes the language from the server and keeps the choice in the web app's cookie", async () => {
    mocked.me.mockResolvedValue(makeMe({ locale: "it" }));
    render(<App />);
    await screen.findByLabelText("Giorno");
    expect(document.documentElement.lang).toBe("it");
    await userEvent.click(screen.getByRole("button", { name: "EN" }));
    expect(await screen.findByLabelText("Day")).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("en");
    expect(document.cookie).toContain("innova_lang=en");
  });

  it("a session that ended goes to the login", async () => {
    mocked.me.mockRejectedValue(new ApiError("unauthorized", 401));
    render(<App />);
    await waitFor(() => expect(session.goToLogin).toHaveBeenCalledTimes(1));
  });

  it("data that cannot be opened is said so, with a retry: never an empty list", async () => {
    mocked.me.mockRejectedValueOnce(new ApiError("data_unavailable", 503)).mockResolvedValue(makeMe());
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("I dati non sono disponibili in questo momento.");
    await userEvent.click(screen.getByRole("button", { name: "Riprova" }));
    expect(await screen.findByLabelText("Day")).toBeInTheDocument();
    expect(mocked.me).toHaveBeenCalledTimes(2);
  });

  it("the day picker moves from a day of predicted items only to a day that mixes in announced ones (their model fields null)", async () => {
    // the shape of the day that went blank: predicted cards carry p_late / slip / reasons, the
    // announced ones (delay emails) carry null for all three
    const predicted = (n: number) => makeCard(n, { key: `predicted-${n}`, source: "predicted", estimated: true, p_late: 0.8, ...{ expected_slip_days: 9, top_reasons: ["r1"] } });
    const announced = (n: number) => makeCard(n, { p_late: null, ...{ expected_slip_days: null, top_reasons: null } });
    const days: Record<string, EventCard[]> = { "2025-12-02": [predicted(1), predicted(2)], "2025-12-03": [announced(3), predicted(4), announced(5)] };
    window.location.hash = "#/?as_of=2025-12-02";
    mocked.me.mockResolvedValue(makeMe({ max_as_of: "2025-12-31" }));
    mocked.events.mockImplementation(async (asOf: string) => ({ ...makeEvents(days[asOf]), as_of: asOf }));
    mocked.dayDecisions.mockResolvedValue(makeDecided());
    mocked.arrivals.mockResolvedValue({ as_of: "2025-12-03", available: false, items: [] });
    render(<App />);
    await waitFor(() => expect(document.querySelectorAll("a[data-row]")).toHaveLength(2));
    fireEvent.change(screen.getByLabelText("Day"), { target: { value: "2025-12-03" } });
    await waitFor(() => expect(document.querySelectorAll("a[data-row]")).toHaveLength(3));
    expect(window.location.hash).toBe("#/?as_of=2025-12-03");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(screen.queryByTestId("page-error")).toBeNull();
  });

  describe("the collapsible navigation", () => {
    afterEach(() => saveNavCollapsed(false));

    it("collapses to the icon rail and back, by mouse and keyboard, and this browser keeps the choice", async () => {
      mocked.me.mockResolvedValue(makeMe());
      mocked.events.mockResolvedValue(makeEvents([makeCard(1), makeCard(2)]));
      mocked.dayDecisions.mockResolvedValue(makeDecided());
      const { container } = render(<App />);
      const app = container.querySelector(".application");
      const toggle = await screen.findByRole("button", { name: "Collapse the navigation" });
      expect(toggle).toHaveAttribute("aria-expanded", "true");
      expect(app).toHaveClass("nav-open");

      await userEvent.click(toggle);
      expect(app).toHaveClass("nav-closed");
      expect(toggle).toHaveAccessibleName("Expand the navigation");
      expect(toggle).toHaveAttribute("aria-expanded", "false");
      expect(loadNavCollapsed()).toBe(true);
      // the rail hides the label text: every link keeps its name, the to-do count stays on screen
      const nav = screen.getByRole("navigation", { name: "Main" });
      const today = await within(nav).findByRole("link", { name: "Supplier follow-up (2)" });
      expect(today.querySelector("em")).toHaveTextContent("2");
      expect(within(nav).getByRole("link", { name: "Orders at risk" })).toHaveAttribute("title", "Orders at risk");

      toggle.focus();
      await userEvent.keyboard("{Enter}");
      expect(app).toHaveClass("nav-open");
      expect(toggle).toHaveAccessibleName("Collapse the navigation");
      expect(loadNavCollapsed()).toBe(false);
      expect(within(nav).getByRole("link", { name: /Supplier follow-up/ })).not.toHaveAttribute("aria-label");
    });

    it("opens collapsed when this browser collapsed it before", async () => {
      saveNavCollapsed(true);
      mocked.me.mockResolvedValue(makeMe());
      const { container } = render(<App />);
      expect(await screen.findByRole("button", { name: "Expand the navigation" })).toBeInTheDocument();
      expect(container.querySelector(".application")).toHaveClass("nav-closed");
    });

    it("blocked storage: the navigation opens and the toggle still works", async () => {
      vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
        throw new Error("blocked");
      });
      vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
        throw new Error("blocked");
      });
      mocked.me.mockResolvedValue(makeMe());
      const { container } = render(<App />);
      await userEvent.click(await screen.findByRole("button", { name: "Collapse the navigation" }));
      expect(container.querySelector(".application")).toHaveClass("nav-closed");
    });
  });

  it("the navigation keeps the day of the link", async () => {
    window.location.hash = "#/orders?as_of=2025-03-04";
    mocked.me.mockResolvedValue(makeMe());
    render(<App />);
    await screen.findByLabelText("Day");
    expect(screen.getByRole("link", { name: "Supplier follow-up" })).toHaveAttribute("href", "#/?as_of=2025-03-04");
    expect(screen.getByRole("link", { name: "Orders at risk" })).toHaveAttribute("aria-current", "page");
  });
});

describe("no data package yet (fresh install, before the first ERP export)", () => {
  const noData = (over: Partial<MeWithoutData> = {}): MeWithoutData => {
    return { ...makeMe(), data_available: false, default_as_of: null, max_as_of: null, export_date: null, last_complete_day: null, ...over };
  };

  afterEach(() => {
    window.location.hash = "";
  });

  it("an admin keeps the menu and lands on Settings, where Connections runs the first export", async () => {
    mocked.me.mockResolvedValue(noData({ role: "admin", screens: ["today", "orders", "event", "suppliers", "customers", "settings"] }));
    mocked.users.mockResolvedValue({
      role_model: "v2",
      scoping: false,
      users: [{ id: 1, display_name: "Test Admin", email: "admin@test.example", role: "admin", scoped: false, suppliers: [], buyer_codes: [] }],
      supplier_accounts: [],
      buyer_codes: [],
    });
    mocked.connections.mockResolvedValue(CONNECTIONS);
    render(<App />);
    expect(await screen.findByTestId("no-data-banner")).toHaveTextContent("No data yet");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByText("Settings")).toBeInTheDocument();
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/settings/));
    expect(await screen.findByRole("heading", { name: "Connections" })).toBeInTheDocument();
    // no day to pick and no data call
    expect(screen.queryByLabelText("Day")).toBeNull();
    expect(mocked.events).not.toHaveBeenCalled();
  });

  it("a data screen says how to get the data instead of failing", async () => {
    window.location.hash = "#/orders";
    mocked.me.mockResolvedValue(noData({ role: "admin", screens: ["today", "orders", "event", "suppliers", "customers", "settings"] }));
    render(<App />);
    const empty = await screen.findByTestId("no-data");
    expect(empty).toHaveTextContent("Connect the ERP database in Settings → Connections and run the export.");
    expect(within(empty).getByRole("link", { name: "Open Settings → Connections" })).toHaveAttribute("href", expect.stringMatching(/^#\/settings/));
    expect(mocked.events).not.toHaveBeenCalled();
  });

  it("a role without Settings is told to ask an administrator", async () => {
    mocked.me.mockResolvedValue(noData());
    render(<App />);
    expect(await screen.findByTestId("no-data")).toHaveTextContent("Ask an administrator to connect the ERP database");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });
});
