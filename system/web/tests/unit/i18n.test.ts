import { describe, expect, it } from "vitest";

import { DEFAULT_LOCALE, isLocale, resolveLocale } from "@/lib/i18n/config";
import { en } from "@/lib/i18n/en";
import { it as itMessages } from "@/lib/i18n/it";
import { makeT } from "@/lib/i18n/translate";

const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("dictionaries", () => {
  it("Italian and English have the same keys", () => {
    expect(Object.keys(itMessages).sort()).toEqual(Object.keys(en).sort());
  });

  it("every message keeps the same placeholders in both languages", () => {
    for (const [key, text] of Object.entries(en)) {
      expect(placeholders(itMessages[key as keyof typeof en]), key).toEqual(placeholders(text));
    }
  });

  it("no message is empty", () => {
    for (const text of [...Object.values(en), ...Object.values(itMessages)]) expect(text.trim()).not.toBe("");
  });
});

describe("locale", () => {
  it.each([
    ["it", "it"],
    ["en", "en"],
    ["fr", "it"],
    [undefined, "it"],
    ["", "it"],
  ])("%s -> %s", (raw, want) => {
    expect(resolveLocale(raw)).toBe(want);
  });

  it("defaults to Italian", () => {
    expect(DEFAULT_LOCALE).toBe("it");
    expect(isLocale("en")).toBe(true);
    expect(isLocale("EN")).toBe(false);
  });
});

describe("t()", () => {
  it("fills placeholders and leaves unknown ones", () => {
    expect(makeT("en")("forbidden.text", { role: "sales" })).toContain("(sales)");
    expect(makeT("en")("forbidden.text")).toContain("{role}");
    expect(makeT("it")("login.submit")).toBe("Accedi");
    expect(makeT().locale).toBe("it");
  });
});
