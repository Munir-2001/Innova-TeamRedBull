import { describe, expect, it } from "vitest";

import { AssistantAnswer, WhatIfInput } from "@/lib/api/events";
import {
  answerSource,
  buildWhatIf,
  factLabel,
  factValue,
  fallbackNote,
  QUESTION_MAX,
  questionError,
  SUGGESTIONS,
  toolInputText,
} from "@/lib/assistant";
import { makeT } from "@/lib/i18n/translate";

const EN = makeT("en");
const IT = makeT("it");

describe("questionError", () => {
  it.each([
    ["Why this urgency?", null],
    ["  perché?  ", null],
    ["", "Type a question"],
    ["   ", "Type a question"],
    ["x".repeat(QUESTION_MAX + 1), `Keep the question under ${QUESTION_MAX} characters`],
  ])("%j -> %j", (question, expected) => {
    expect(questionError(question, EN)).toBe(expected);
  });

  it("the suggestions are valid questions", () => {
    expect(Object.values(SUGGESTIONS).map((key) => questionError(EN(key), EN))).toEqual([null, null]);
    expect(Object.values(SUGGESTIONS).map((key) => IT(key))).toEqual(["Perché questa urgenza?", "Quali clienti sono in ritardo?"]);
    expect(questionError("", IT)).toBe("Scrivi una domanda");
  });
});

describe("buildWhatIf", () => {
  it("a date alone moves the whole quantity", () => {
    expect(buildWhatIf("2025-06-24", "", EN)).toEqual({
      ok: true,
      whatIf: { date: "2025-06-24" },
      question: "What if it arrives on 2025-06-24?",
    });
  });

  it("a quantity (comma decimals too) becomes qty", () => {
    expect(buildWhatIf("2025-06-24", " 4,5 ", EN)).toEqual({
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
    expect(buildWhatIf(date, qty, EN)).toEqual({ ok: false, error });
  });

  it("asks in Italian in the Italian UI", () => {
    expect(buildWhatIf("2025-06-24", "3", IT)).toMatchObject({ ok: true, question: "E se arrivano 3 pezzi il 2025-06-24?" });
    expect(buildWhatIf("2025-06-24", "", IT)).toMatchObject({ question: "E se arriva il 2025-06-24?" });
  });

  it("the built what-if passes the API schema", () => {
    const built = buildWhatIf("2025-06-24", "3", EN);
    expect(built.ok && WhatIfInput.safeParse(built.whatIf).success).toBe(true);
  });
});

describe("facts and tools", () => {
  it("labels known facts and humanises unknown ones", () => {
    expect(factLabel("customer_lines_late_what_if", EN)).toBe("Customer lines late in the what-if");
    expect(factLabel("some_new_fact", EN)).toBe("Some new fact");
  });

  it("formats values: actions by label, null as a dash", () => {
    expect(factValue("action_what_if", "chase_and_reconfirm_customers", EN)).toBe("chase + reconfirm");
    expect(factValue("action", "something_else", EN)).toBe("something_else");
    expect(factValue("worst_margin_days", null, EN)).toBe("—");
    expect(factValue("worst_margin_days", -1, EN)).toBe("-1");
    expect(factValue("urgency", "High", EN)).toBe("High");
    expect(factValue("urgency", "High", IT)).toBe("Alta");
    expect(factValue("urgency", "Unknown", IT)).toBe("Unknown");
    expect(factValue("priority", 1234.5, IT)).toBe("1.234,5");
    expect(factLabel("customer_lines_late", IT)).toBe("Righe cliente in ritardo");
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
    // older agents send no fallback_reason / model
    expect(parsed.fallback_reason).toBeNull();
    expect(parsed.model).toBeNull();
  });

  it("parses a model answer and a fallback", () => {
    const base = {
      kind: "customers",
      text: "From the tools: 1 line late",
      language: "en",
      tools_called: [{ name: "impact", input: { event_id: 22 } }],
      numbers_ok: true,
      facts: {},
      as_of: "2025-06-16",
      key: "announced-22",
      estimated: false,
    };
    const llm = AssistantAnswer.parse({ ...base, source: "llm", fallback_reason: null, model: "qwen2.5:14b" });
    expect(llm.source).toBe("llm");
    const fb = AssistantAnswer.parse({ ...base, source: "rules", fallback_reason: "numbers_check", model: "qwen2.5:14b" });
    expect(fb.fallback_reason).toBe("numbers_check");
    expect(() => AssistantAnswer.parse({ ...base, source: "other" })).toThrow();
  });
});

describe("answer source and fallback note", () => {
  it.each([
    [{ source: "llm", model: "qwen2.5:14b" }, "Answered by the model (qwen2.5:14b)"],
    [{ source: "llm", model: null }, "Answered by the model"],
    [{ source: "rules", model: null }, "Answered by the rules"],
    [{ source: "rules", model: "qwen2.5:14b" }, "Answered by the rules"],
  ] as const)("%j -> %s", (answer, expected) => {
    expect(answerSource(answer, EN)).toBe(expected);
  });

  it.each([
    [null, null],
    ["", null],
    ["numbers_check", "The model's answer was not used (a number of the model's answer was not in the tool outputs); this is the rule-based answer."],
    ["timeout", "The model's answer was not used (the model took too long); this is the rule-based answer."],
    ["something_new", "The model's answer was not used (something new); this is the rule-based answer."],
  ])("%j -> %j", (reason, expected) => {
    expect(fallbackNote(reason, EN)).toBe(expected);
  });
});
