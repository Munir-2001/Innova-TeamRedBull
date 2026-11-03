import { describe, expect, it } from "vitest";

import { SupplierDraft } from "@/lib/api/events";
import { defaultDraftLanguage, draftText, isDraftUse, mailtoHref, supplierLanguageCode } from "@/lib/drafts";

describe("supplier draft helpers", () => {
  it.each([
    ["it", null, "it"],
    ["en", undefined, "en"],
    ["en", "it", "it"],
    ["it", "en", "en"],
    ["it", "fr", "en"],
    ["it", "de", "en"],
    ["en", "es", "en"],
    ["it", "xx", "it"],
    ["en", "", "en"],
  ] as const)("UI %s, supplier %s -> %s", (ui, supplier, expected) => {
    expect(defaultDraftLanguage(ui, supplier)).toBe(expected);
  });

  it("shows the supplier language as an upper-case code, or nothing when unknown", () => {
    expect(supplierLanguageCode("en")).toBe("EN");
    expect(supplierLanguageCode("de")).toBe("DE");
    expect(supplierLanguageCode(null)).toBeNull();
    expect(supplierLanguageCode("english")).toBeNull();
  });

  it("copies subject, blank line, body", () => {
    expect(draftText("Ordine O1 /1", "Gentile fornitore,\nciao")).toBe("Ordine O1 /1\n\nGentile fornitore,\nciao");
  });

  it("builds a mailto link without recipient, encoded, with CRLF line breaks", () => {
    const href = mailtoHref("Ordine O202500001370 /1: sollecito", "Gentile fornitore,\nquantità 25 & più");
    expect(href.startsWith("mailto:?subject=")).toBe(true);
    const params = new URLSearchParams(href.slice("mailto:?".length));
    expect(params.get("subject")).toBe("Ordine O202500001370 /1: sollecito");
    expect(params.get("body")).toBe("Gentile fornitore,\r\nquantità 25 & più");
    expect(href).not.toMatch(/mailto:[^?]/);
  });

  it("knows the two draft uses", () => {
    expect(isDraftUse("draft_copied")).toBe(true);
    expect(isDraftUse("draft_opened")).toBe(true);
    expect(isDraftUse("draft_sent")).toBe(false);
    expect(isDraftUse(1)).toBe(false);
  });

  it("parses a draft of the agent and refuses anything that is not draft-only", () => {
    const draft = {
      key: "announced-22",
      event_id: 22,
      as_of: "2025-06-16",
      action: "chase",
      language: "it",
      drafted: true,
      refused_reason: null,
      subject: "Ordine",
      body: "Gentile fornitore,",
      source: "template",
      fallback_reason: null,
      draft_only: true,
    };
    expect(SupplierDraft.parse(draft).language).toBe("it");
    expect(() => SupplierDraft.parse({ ...draft, draft_only: false })).toThrow();
    expect(() => SupplierDraft.parse({ ...draft, language: "fr" })).toThrow();
  });
});
