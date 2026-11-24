import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { AssistantAnswer } from "../api/engine";
import { DAY } from "../test/fixtures";
import { Assistant } from "./Assistant";
import { buildQuestion, buildWhatIf } from "./AssistantAnswer";

vi.mock("../api/client", async (original) => {
  const { mockClient } = await import("../test/mockClient");
  return mockClient(await original<typeof import("../api/client")>());
});

const mocked = vi.mocked(api);
const KEY = "announced-1";

const ANSWER: AssistantAnswer = {
  kind: "why",
  text: "Chase: two customer lines ship late.",
  language: "en",
  tools_called: [{ name: "impact", input: { event_id: 1 } }],
  numbers_ok: true,
  facts: { customer_lines_late: 2, action: "chase" },
  estimated: true,
  source: "rules",
  fallback_reason: null,
  model: null,
};

/** Iadi's heron, opened: the panel asks nothing until a click. */
async function show() {
  const view = render(<Assistant eventKey={KEY} day={{ asOf: DAY, mode: "announced" }} lang="en" defaultDate="2025-07-04" />);
  expect(screen.queryByRole("region", { name: "Ask about this delay" })).toBeNull(); // closed: hidden
  await userEvent.click(screen.getByRole("button", { name: "Open the Airone assistant" }));
  expect(screen.getByRole("region", { name: "Ask about this delay" })).toBeVisible();
  expect(mocked.ask).not.toHaveBeenCalled();
  return view;
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
});

describe("the assistant on the case (Iadi's heron panel)", () => {
  it("asks why on a click and shows the rules' answer with its facts and tools", async () => {
    mocked.ask.mockResolvedValue(ANSWER);
    await show();
    await userEvent.click(screen.getByRole("button", { name: /Why this proposal/ }));
    expect(mocked.ask).toHaveBeenCalledWith(DAY, KEY, "announced", { question: "Why this proposal?", lang: "en" });
    const answer = await screen.findByTestId("assistant-answer");
    expect(answer).toHaveTextContent("two customer lines ship late");
    expect(screen.getByTestId("assistant-source")).toHaveTextContent("Answered by the rules");
    expect(screen.getByTestId("assistant-source")).toHaveTextContent("our estimate");
    expect(answer).toHaveTextContent("customer lines late");
    expect(answer).toHaveTextContent("Chase");
    expect(answer).toHaveTextContent("Tools used: impact");
  });

  it("a what-if sends the exact date and quantity", async () => {
    mocked.ask.mockResolvedValue({ ...ANSWER, kind: "what_if" });
    await show();
    await userEvent.type(screen.getByLabelText("Quantity (empty = all)"), "5");
    await userEvent.click(screen.getByRole("button", { name: /What if it arrives/ }));
    expect(mocked.ask).toHaveBeenCalledWith(DAY, KEY, "announced", { question: "What if 5 arrive on 04/07/2025?", what_if: { date: "2025-07-04", qty: 5 }, lang: "en" });
  });

  it("a free question; an empty one is not sent", async () => {
    mocked.ask.mockResolvedValue(ANSWER);
    await show();
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Your question"), "   {enter}");
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    expect(mocked.ask).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText("Your question"));
    await userEvent.type(screen.getByLabelText("Your question"), "which order first?{enter}");
    await waitFor(() => expect(mocked.ask).toHaveBeenCalledWith(DAY, KEY, "announced", { question: "which order first?", lang: "en" }));
  });

  it("the model's answer names it; unchecked numbers are flagged; a fallback says why", async () => {
    mocked.ask.mockResolvedValue({ ...ANSWER, source: "llm", model: "test-model", numbers_ok: false, fallback_reason: null });
    await show();
    await userEvent.click(screen.getByRole("button", { name: /Which customers/ }));
    expect(await screen.findByTestId("assistant-source")).toHaveTextContent("Answered by the model (test-model)");
    expect(screen.getByRole("alert")).toHaveTextContent("Some numbers could not be checked");
    mocked.ask.mockResolvedValue({ ...ANSWER, fallback_reason: "numbers_mismatch" });
    await userEvent.click(screen.getByRole("button", { name: /Which customers/ }));
    expect(await screen.findByText(/replaced by the rules' one \(numbers mismatch\)/)).toBeInTheDocument();
  });

  it("the conversation keeps the question and the answer, and starts again on request", async () => {
    mocked.ask.mockResolvedValue(ANSWER);
    await show();
    await userEvent.click(screen.getByRole("button", { name: /Why this proposal/ }));
    await screen.findByTestId("assistant-answer");
    expect(screen.getByText("Why this proposal?", { selector: ".bf-bubble" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(screen.queryByTestId("assistant-answer")).toBeNull();
  });

  it("an error is a localised message", async () => {
    mocked.ask.mockRejectedValue(new ApiError("timeout", 504));
    await show();
    await userEvent.click(screen.getByRole("button", { name: /Why this proposal/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The answer took too long.");
  });

  it.each([
    ["", "", false],
    ["2025-07-04", "", true],
    ["2025-07-04", "2,5", true],
    ["2025-07-04", "-1", false],
    ["2025-07-04", "x", false],
  ])("what-if %s qty %s ok: %s", (date, qty, ok) => {
    expect(buildWhatIf(date, qty, "en").ok).toBe(ok);
  });

  it("caps the question", () => {
    const built = buildQuestion(`  ${"x".repeat(600)}`, "it");
    expect(built.ok && built.question.length).toBe(500);
  });
});
