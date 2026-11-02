import { describe, expect, it } from "vitest";

import { AssistantAnswer, WhatIfInput } from "@/lib/api/events";
import { buildWhatIf, factLabel, factValue, QUESTION_MAX, questionError, SUGGESTIONS, toolInputText } from "@/lib/assistant";

describe("questionError", () => {
  it.each([
    ["Why this urgency?", null],
    ["  perché?  ", null],
    ["", "Type a question"],
    ["   ", "Type a question"],
    ["x".repeat(QUESTION_MAX + 1), `Keep the question under ${QUESTION_MAX} characters`],
  ])("%j -> %j", (question, expected) => {
    expect(questionError(question)).toBe(expected);
  });

  it("the suggestions are valid questions", () => {
    expect(Object.values(SUGGESTIONS).map(questionError)).toEqual([null, null]);
  });
});

describe("buildWhatIf", () => {
  it("a date alone moves the whole quantity", () => {
    expect(buildWhatIf("2025-06-24", "")).toEqual({
      ok: true,
      whatIf: { date: "2025-06-24" },
      question: "What if it arrives on 2025-06-24?",
    });
  });

  it("a quantity (comma decimals too) becomes qty", () => {
    expect(buildWhatIf("2025-06-24", " 4,5 ")).toEqual({
      ok: true,
      whatIf: { date: "2025-06-24", qty: 4.5 },
      question: "What if 4.5 pcs arrive on 2025-06-24?",
    });
  });

  it.each([
    ["", "", "Pick an arrival date"],
    ["24/06/2025", "", "Pick an arrival date"],
    ["2025-06-24", "abc", "The quantity must be a positive number"],
    ["2025-06-24", "0", "The quantity must be a positive number"],
    ["2025-06-24", "-3", "The quantity must be a positive number"],
  ])("refuses date %j qty %j", (date, qty, error) => {
    expect(buildWhatIf(date, qty)).toEqual({ ok: false, error });
  });

  it("the built what-if passes the API schema", () => {
    const built = buildWhatIf("2025-06-24", "3");
    expect(built.ok && WhatIfInput.safeParse(built.whatIf).success).toBe(true);
  });
});

describe("facts and tools", () => {
  it("labels known facts and humanises unknown ones", () => {
    expect(factLabel("customer_lines_late_what_if")).toBe("Customer lines late in the what-if");
    expect(factLabel("some_new_fact")).toBe("Some new fact");
  });

  it("formats values: actions by label, null as a dash", () => {
    expect(factValue("action_what_if", "chase_and_reconfirm_customers")).toBe("chase + reconfirm");
    expect(factValue("action", "something_else")).toBe("something_else");
    expect(factValue("worst_margin_days", null)).toBe("—");
    expect(factValue("worst_margin_days", -1)).toBe("-1");
    expect(factValue("urgency", "High")).toBe("High");
  });

  it("shows a tool input on one line", () => {
    expect(toolInputText({ event_id: 22, mode: "announced" })).toBe('{"event_id":22,"mode":"announced"}');
  });

  it("parses an answer of the agent", () => {
    const parsed = AssistantAnswer.parse({
      kind: "why",
      text: "Urgency High",
      language: "en",
      tools_called: [{ name: "propose_action", input: { impact: "output of impact (day's run)" } }],
      numbers_ok: true,
      facts: { urgency: "High", customer_lines_late: 1, worst_margin_days: null },
      as_of: "2025-06-16",
      key: "announced-22",
      estimated: false,
      source: "rules",
    });
    expect(parsed.tools_called[0].name).toBe("propose_action");
  });
});
