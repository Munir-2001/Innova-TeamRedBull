import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LocaleProvider, saveLocale, useLocale, useT } from "@/lib/i18n/client";
import { DEFAULT_LOCALE, isLocale, resolveLocale } from "@/lib/i18n/config";
import { dayPickerLocale } from "@/lib/i18n/day-picker";
import { en } from "@/lib/i18n/en";
import { it as itMessages } from "@/lib/i18n/it";
import { hasMessage, makeT, pluralForm, translate, translatePlural } from "@/lib/i18n/translate";

const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("dictionaries", () => {
  it("Italian and English have the same keys", () => {
    expect(Object.keys(itMessages).sort()).toEqual(Object.keys(en).sort());
  });

  it("every message keeps the same placeholders in both languages", () => {
    const mismatched = Object.keys(en).filter(
      (key) => placeholders(en[key as keyof typeof en]).join() !== placeholders(itMessages[key as keyof typeof en]).join(),
    );
    expect(mismatched).toEqual([]);
  });

  it("no message is empty", () => {
    expect(Object.entries(itMessages).filter(([, text]) => !text.trim())).toEqual([]);
  });
});

describe("locale cookie", () => {
  it.each([
    ["it", "it"],
    ["en", "en"],
    [undefined, "it"],
    ["fr", "it"],
    ["EN", "it"],
  ])("%j -> %s", (raw, locale) => {
    expect(resolveLocale(raw)).toBe(locale);
  });

  it("defaults to Italian", () => {
    expect(DEFAULT_LOCALE).toBe("it");
    expect(isLocale("en")).toBe(true);
    expect(isLocale(3)).toBe(false);
  });
});

describe("t()", () => {
  it("fills placeholders and leaves unknown ones", () => {
    expect(translate("en", "asof.label", { date: "30/06/2025" })).toBe("As of 30/06/2025. Change date");
    expect(translate("it", "asof.label", { date: "30/06/2025" })).toBe("Alla data 30/06/2025. Cambia data");
    expect(translate("en", "asof.label")).toBe("As of {date}. Change date");
    expect(translate("en", "asof.label", { other: 1 })).toBe("As of {date}. Change date");
  });

  it("picks the plural form", () => {
    const t = makeT("it");
    expect(t.n("today.announced", 1)).toBe("1 ritardo annunciato");
    expect(t.n("today.announced", 5)).toBe("5 ritardi annunciati");
    expect(makeT("en").n("demo.resetDone", 2, { date: "x" })).toBe("Demo reset: 2 decisions hidden, back to x");
    expect(makeT().locale).toBe("it");
  });

  it("knows which runtime strings are message keys", () => {
    expect(hasMessage("proposal.chase")).toBe(true);
    expect(hasMessage("proposal.toString")).toBe(false);
  });

  it("gives the calendar Italian names in IT only", () => {
    expect(dayPickerLocale("it")?.code).toBe("it");
    expect(dayPickerLocale("en")).toBeUndefined();
  });
});

function Probe() {
  const t = useT();
  return (
    <span data-locale={useLocale()}>
      {t("nav.today")}
    </span>
  );
}

describe("plurals (Intl.PluralRules)", () => {
  it.each([
    ["it", 0, "other"],
    ["it", 1, "one"],
    ["it", 2, "other"],
    ["it", 1.5, "other"],
    ["it", 1_000_000, "other"], // CLDR "many" folds onto the dictionary's other form
    ["en", 0, "other"],
    ["en", 1, "one"],
    ["en", 7, "other"],
  ] as const)("%s %d -> %s", (locale, n, form) => {
    expect(pluralForm(locale, n)).toBe(form);
  });

  it("t.n and translatePlural pick the form and fill n", () => {
    expect(makeT("it").n("event.demands", 1)).toBe("1 fabbisogno");
    expect(makeT("it").n("event.demands", 2)).toBe("2 fabbisogni");
    expect(makeT("en").n("event.demands", 1)).toBe("1 demand");
    expect(makeT("en").n("today.customerLinesLate", 1)).toBe("customer line late");
    expect(makeT("it").n("today.customerLinesLate", 3)).toBe("righe cliente in ritardo");
    expect(translatePlural("it", "unit.days", 1)).toBe("1 giorno");
    expect(translatePlural("en", "unit.days", 0)).toBe("0 days");
  });
});

describe("LocaleProvider", () => {
  it("renders Italian without a provider and English inside an EN provider", () => {
    const { rerender } = render(<Probe />);
    expect(screen.getByText("Oggi")).toHaveAttribute("data-locale", "it");
    rerender(
      <LocaleProvider locale="en">
        <Probe />
      </LocaleProvider>,
    );
    expect(screen.getByText("Today")).toHaveAttribute("data-locale", "en");
  });

  it("saves the choice in a cookie", () => {
    saveLocale("en");
    expect(document.cookie).toContain("innova_lang=en");
  });
});
