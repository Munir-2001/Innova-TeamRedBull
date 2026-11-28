import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import { CONNECTIONS } from "../test/fixtures";
import { ConnectionsSection, gmailResult, hhmm, labelOf, when } from "./Connections";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const notify = vi.fn();

function show(lang: "en" | "it" = "en") {
  return render(<ConnectionsSection lang={lang} notify={notify} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  notify.mockReset();
  window.location.hash = "#/settings";
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Connections: the ERP database", () => {
  it("shows the settings, never a secret, and the unmapped tables and last run", async () => {
    mocked.connections.mockResolvedValue(CONNECTIONS);
    show();
    const card = await screen.findByTestId("erp-card");
    expect(within(card).getByLabelText("Host")).toHaveValue("erp.example.test");
    expect(within(card).getByTestId("secret-saved")).toHaveTextContent("•••• saved");
    expect(card.querySelector('input[type="password"]')).toBeNull();
    expect(within(card).getByTestId("erp-status")).toHaveTextContent("working");
    expect(within(card).getByTestId("erp-unmapped")).toHaveTextContent("po_lines, bom_line");
    expect(within(card).getByTestId("erp-last-export")).toHaveTextContent("tables not mapped");
    expect(within(card).getByLabelText("Every hour from")).toHaveValue("07:00");
  });

  it("saves without the password unless it is replaced, then with it", async () => {
    mocked.connections.mockResolvedValue(CONNECTIONS);
    mocked.saveErp.mockResolvedValue(CONNECTIONS.erp);
    show();
    const card = await screen.findByTestId("erp-card");
    await userEvent.clear(within(card).getByLabelText("Database"));
    await userEvent.type(within(card).getByLabelText("Database"), "other");
    await userEvent.click(within(card).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Connection saved"));
    const first = mocked.saveErp.mock.calls[0][0];
    expect(first).not.toHaveProperty("password");
    expect(first).toMatchObject({ database: "other", schedule: { hourly_from: "07:00", daily_at: "02:00" } });

    const again = await screen.findByTestId("erp-card");
    await userEvent.click(within(again).getByRole("button", { name: "Replace" }));
    await userEvent.type(within(again).getByLabelText("Password"), "new-pw");
    await userEvent.click(within(again).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(mocked.saveErp).toHaveBeenCalledTimes(2));
    expect(mocked.saveErp.mock.calls[1][0]).toMatchObject({ password: "new-pw" });
  });

  it("tests the connection and shows ok or the error class", async () => {
    mocked.connections.mockResolvedValue(CONNECTIONS);
    mocked.testErp.mockResolvedValueOnce({ ok: true, error_class: null, tested_at: null });
    mocked.testErp.mockResolvedValueOnce({ ok: false, error_class: "timeout", tested_at: null });
    show();
    const card = await screen.findByTestId("erp-card");
    await userEvent.click(within(card).getByRole("button", { name: "Test connection" }));
    expect(await within(card).findByRole("status")).toHaveTextContent("Connection works");
    await userEvent.click(within(card).getByRole("button", { name: "Test connection" }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("Connection failed: timeout");
  });

  it("runs the export, and says when one is already running", async () => {
    mocked.connections.mockResolvedValue(CONNECTIONS);
    mocked.exportErp.mockResolvedValueOnce({ ...CONNECTIONS.erp.last_export!, status: "queued" });
    mocked.exportErp.mockRejectedValueOnce(new ApiError("changed", 409));
    show();
    await userEvent.click(within(await screen.findByTestId("erp-card")).getByRole("button", { name: "Run export now" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Export started"));
    await waitFor(() => expect(mocked.connections).toHaveBeenCalledTimes(2)); // reloaded
    const card = await screen.findByTestId("erp-card");
    await userEvent.click(within(card).getByRole("button", { name: "Run export now" }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("already running");
  });

  it("without the server key everything is disabled and says why", async () => {
    mocked.connections.mockResolvedValue({ ...CONNECTIONS, configured: false, erp: { ...CONNECTIONS.erp, export_enabled: false } });
    show("it");
    expect(await screen.findByTestId("not-configured")).toHaveTextContent("CONNECTIONS_KEY");
    const card = screen.getByTestId("erp-card");
    for (const button of within(card).getAllByRole("button").filter((b) => b.classList.contains("state-action"))) expect(button).toBeDisabled();
    expect(card).toHaveTextContent("ERP_EXPORT_ROOT");
  });
});

describe("Connections: Gmail", () => {
  it("connects through Google's consent URL only", async () => {
    mocked.connections.mockResolvedValue(CONNECTIONS);
    mocked.startGmail.mockResolvedValue({ auth_url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" });
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign, hash: "#/settings", origin: "http://localhost:3100" });
    show();
    const card = await screen.findByTestId("gmail-card");
    expect(within(card).getByLabelText(/Redirect URI/)).toHaveValue(CONNECTIONS.gmail.redirect_uri);
    expect(card).toHaveTextContent("gmail.readonly");
    await userEvent.click(within(card).getByRole("button", { name: "Connect Gmail" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?x=1"));
  });

  it("needs the client saved before connecting; suggests this site's redirect URI", async () => {
    mocked.connections.mockResolvedValue({ ...CONNECTIONS, gmail: { ...CONNECTIONS.gmail, client_secret_saved: false, redirect_uri: "" } });
    mocked.saveGmail.mockResolvedValue(CONNECTIONS.gmail);
    show();
    const card = await screen.findByTestId("gmail-card");
    expect(within(card).getByRole("button", { name: "Connect Gmail" })).toBeDisabled();
    expect(within(card).getByLabelText(/Redirect URI/)).toHaveValue(`${window.location.origin}/api/connections/gmail/callback`);
    await userEvent.type(within(card).getByLabelText("OAuth client secret"), "cs-1");
    await userEvent.click(within(card).getByRole("button", { name: "Save connection" }));
    await waitFor(() => expect(mocked.saveGmail).toHaveBeenCalled());
    expect(mocked.saveGmail.mock.calls[0][0]).toMatchObject({ client_secret: "cs-1", client_id: CONNECTIONS.gmail.client_id });
  });

  it("shows the connected account and disconnects", async () => {
    const connected = { ...CONNECTIONS, gmail: { ...CONNECTIONS.gmail, connected: true, account: "acquisti@innova.example", last_sync_at: "2026-11-28T09:00:00Z" } };
    mocked.connections.mockResolvedValue(connected);
    mocked.disconnectGmail.mockResolvedValue(CONNECTIONS.gmail);
    show();
    const card = await screen.findByTestId("gmail-card");
    expect(within(card).getByTestId("gmail-status")).toHaveTextContent("Connected: acquisti@innova.example");
    await userEvent.click(within(card).getByRole("button", { name: "Disconnect" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Gmail disconnected"));
  });

  it("tells the outcome of Google's redirect back", async () => {
    window.location.hash = "#/settings?gmail=state";
    mocked.connections.mockResolvedValue(CONNECTIONS);
    show();
    expect(await screen.findByTestId("gmail-result")).toHaveTextContent("could not be checked");
  });

  it("a failed load says so", async () => {
    mocked.connections.mockRejectedValue(new ApiError("forbidden", 403));
    show();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});

describe("helpers", () => {
  it("parse and format", () => {
    expect(gmailResult("#/settings?gmail=connected")).toBe("connected");
    expect(gmailResult("#/settings?gmail=other")).toBeNull();
    expect(gmailResult("#/settings")).toBeNull();
    expect(hhmm("07:00:00")).toBe("07:00");
    expect(hhmm(null)).toBe("");
    expect(labelOf("it", "connStatus_", "connected")).toBe("collegata");
    expect(labelOf("en", "run_", "unknown_state")).toBe("unknown_state");
    expect(labelOf("en", "run_", null)).toBe("—");
    expect(when(null, "en")).toBe("never");
  });
});
