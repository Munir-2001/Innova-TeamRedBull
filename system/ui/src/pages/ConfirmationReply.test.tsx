import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { ConfirmationReply } from "../api/engine";
import { session } from "../api/session";
import { DAY } from "../test/fixtures";
import { ReplyPanel } from "./ConfirmationReply";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const ID = "e-1:0";

function reply(over: Partial<ConfirmationReply> = {}, language: "it" | "en" = "it"): ConfirmationReply {
  return {
    id: ID,
    as_of: DAY,
    sent_date: "2025-06-10",
    section: "mismatched",
    po_number: "PO-TEST-1",
    language,
    supplier_language: null,
    plan: {
      id: ID,
      replyable: true,
      not_replyable: null,
      asks: [
        { ask: "correct_price", kind: "price", po_line_no: [2], po_value: "€2.50", confirmed_value: "€2.75" },
        { ask: "keep_original_date", kind: "date", po_line_no: [1], po_value: "10/12/2025", confirmed_value: "30/12/2025" },
      ],
      urgency: "High",
      why: [
        { rule: "price_higher", it: "Riga 2: prezzo sopra l'ordine.", en: "Line 2: price above the order." },
        { rule: "date_keep", it: "Riga 1: 4 righe cliente in ritardo.", en: "Line 1: 4 customer lines late." },
      ],
    },
    draft: {
      language,
      drafted: true,
      refused_reason: null,
      subject: `Subject ${language}`,
      body: `Body ${language}`,
      source: "template",
      fallback_reason: "fake_provider",
    },
    ...over,
  };
}

function show(canAct = true, lang: "en" | "it" = "en") {
  const notify = vi.fn();
  render(<ReplyPanel id={ID} asOf={DAY} lang={lang} notify={notify} canAct={canAct} />);
  return notify;
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  vi.spyOn(session, "copy").mockResolvedValue();
  vi.spyOn(session, "openMail").mockImplementation(() => {});
});

describe("the suggested reply of a confirmation", () => {
  it("shows the plan's asks, urgency and why lines in the page language, and the draft", async () => {
    mocked.confirmationReply.mockResolvedValue(reply());
    show();
    const panel = await screen.findByTestId("reply-panel");
    expect(mocked.confirmationReply).toHaveBeenCalledWith(DAY, ID, "en");
    expect(panel).toHaveTextContent("Ask to correct the price · Ask to keep the order date");
    expect(within(panel).getAllByRole("listitem").map((li) => li.getAttribute("data-rule"))).toEqual(["price_higher", "date_keep"]);
    expect(panel).toHaveTextContent("Line 1: 4 customer lines late.");
    expect(screen.getByRole("textbox", { name: "Draft text" })).toHaveValue("Body it");
    expect(screen.getByDisplayValue("Subject it")).toBeInTheDocument();
    expect(screen.getByText("Standard text (not reworded by the AI).")).toBeInTheDocument();
    // the pressed button is the draft's language as the server answered it
    expect(screen.getByRole("button", { name: "Italiano" })).toHaveAttribute("aria-pressed", "true");
  });

  it("copy, open and mark as sent log the kind and the language, never the text", async () => {
    mocked.confirmationReply.mockResolvedValue(reply());
    mocked.confirmationReplyUse.mockResolvedValue({ entry_id: 1, kind: "reply_copied" });
    const notify = show();
    const text = await screen.findByRole("textbox", { name: "Draft text" });
    await userEvent.clear(text);
    await userEvent.type(text, "My own words");
    await userEvent.click(screen.getByRole("button", { name: /Copy reply/ }));
    expect(session.copy).toHaveBeenCalledWith("Subject it\n\nMy own words");
    await userEvent.click(screen.getByRole("button", { name: /Open in mail app/ }));
    expect(session.openMail).toHaveBeenCalledWith("Subject it", "My own words");
    await userEvent.click(screen.getByRole("button", { name: /Mark as sent/ }));
    expect(mocked.confirmationReplyUse.mock.calls.map((c) => c[2])).toEqual([
      { kind: "reply_copied", language: "it" },
      { kind: "reply_opened", language: "it" },
      { kind: "reply_sent", language: "it" },
    ]);
    expect(JSON.stringify(mocked.confirmationReplyUse.mock.calls)).not.toContain("My own words");
    expect(notify.mock.calls.map((c) => c[0])).toEqual(["Reply copied", "Reply opened in your mail app", "Marked as sent"]);
    expect(screen.getByRole("button", { name: /Marked as sent/ })).toBeDisabled();
  });

  it("a failed log says so and keeps the reply", async () => {
    mocked.confirmationReply.mockResolvedValue(reply());
    mocked.confirmationReplyUse.mockRejectedValue(new ApiError("data_unavailable", 503));
    const notify = show();
    await userEvent.click(await screen.findByRole("button", { name: /Mark as sent/ }));
    expect(notify).toHaveBeenCalledWith("The reply use could not be logged.");
    expect(screen.getByRole("button", { name: /Mark as sent/ })).toBeEnabled();
  });

  it.each(["en", "it"] as const)("the reply is in the page language (%s), the standard text included", async (lang) => {
    mocked.confirmationReply.mockImplementation(async (_day, _id, asked) => reply({}, asked ?? "it"));
    show(true, lang);
    expect(await screen.findByDisplayValue(`Body ${lang}`)).toBeInTheDocument();
    expect(mocked.confirmationReply).toHaveBeenCalledWith(DAY, ID, lang);
    expect(screen.getByRole("group", { name: lang === "en" ? "Reply language" : "Lingua della risposta" })).toBeInTheDocument();
  });

  it("follows the page's EN / IT switch with a new draft", async () => {
    mocked.confirmationReply.mockImplementation(async (_day, _id, asked) => reply({}, asked ?? "it"));
    const { rerender } = render(<ReplyPanel id={ID} asOf={DAY} lang="it" notify={vi.fn()} canAct />);
    await screen.findByDisplayValue("Body it");
    rerender(<ReplyPanel id={ID} asOf={DAY} lang="en" notify={vi.fn()} canAct />);
    expect(await screen.findByDisplayValue("Body en")).toBeInTheDocument();
    expect(mocked.confirmationReply).toHaveBeenLastCalledWith(DAY, ID, "en");
  });

  it("Reply language picks the supplier's language for the email, until the page language changes", async () => {
    mocked.confirmationReply.mockImplementation(async (_day, _id, asked) => reply({ supplier_language: "it" }, asked ?? "it"));
    const { rerender } = render(<ReplyPanel id={ID} asOf={DAY} lang="en" notify={vi.fn()} canAct />);
    await screen.findByDisplayValue("Body en");
    expect(screen.getByTestId("supplier-language")).toHaveTextContent("supplier's language: Italiano");
    await userEvent.click(screen.getByRole("button", { name: "Italiano" }));
    expect(await screen.findByDisplayValue("Body it")).toBeInTheDocument();
    expect(mocked.confirmationReply).toHaveBeenLastCalledWith(DAY, ID, "it");
    expect(screen.getByRole("button", { name: "Italiano" })).toHaveAttribute("aria-pressed", "true");
    // the page switches to Italian and back: the reply follows the page again
    rerender(<ReplyPanel id={ID} asOf={DAY} lang="it" notify={vi.fn()} canAct />);
    rerender(<ReplyPanel id={ID} asOf={DAY} lang="en" notify={vi.fn()} canAct />);
    expect(await screen.findByDisplayValue("Body en")).toBeInTheDocument();
  });

  it("read-only roles see the plan and the text, no actions", async () => {
    mocked.confirmationReply.mockResolvedValue(reply());
    show(false);
    await screen.findByTestId("reply-panel");
    expect(screen.queryByRole("button", { name: /Copy reply|Mark as sent/ })).not.toBeInTheDocument();
  });

  it.each([
    ["matched", "Nothing to reply: the confirmation matches the order."],
    ["not_compared", "No reply suggested: check the PDF first."],
  ])("nothing to reply (%s)", async (why, text) => {
    mocked.confirmationReply.mockResolvedValue(reply({ plan: { ...reply().plan, replyable: false, not_replyable: why, asks: [], why: [] }, draft: null }));
    show();
    expect(await screen.findByTestId("reply-nothing")).toHaveTextContent(text);
  });

  it("a refused draft is said plainly", async () => {
    mocked.confirmationReply.mockResolvedValueOnce(reply({ draft: { ...reply().draft!, drafted: false, refused_reason: "numbers check failed", subject: "", body: "" } }));
    show();
    expect(await screen.findByText("No reply for this confirmation.")).toBeInTheDocument();
  });

  it("an error of the call", async () => {
    mocked.confirmationReply.mockRejectedValue(new ApiError("not_found", 404));
    show();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("Italian page labels", async () => {
    mocked.confirmationReply.mockResolvedValue(reply());
    show(true, "it");
    const panel = await screen.findByTestId("reply-panel");
    expect(panel).toHaveTextContent("Chiedi di correggere il prezzo · Chiedi di mantenere la data");
    expect(panel).toHaveTextContent("Riga 1: 4 righe cliente in ritardo.");
    expect(screen.getByRole("button", { name: /Segna come inviata/ })).toBeInTheDocument();
  });
});
