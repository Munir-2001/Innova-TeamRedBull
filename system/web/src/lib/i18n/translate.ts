/** `t()`: message lookup with `{name}` placeholders, for server and client components alike. */
import { DEFAULT_LOCALE, INTL_LOCALE, type Locale } from "./config";
import { en, type MessageKey, type Messages } from "./en";
import { it } from "./it";

export type { MessageKey } from "./en";

const DICTIONARIES: Record<Locale, Messages> = { it, en };

export type Vars = Readonly<Record<string, string | number>>;

/** Message bases that have both a `.one` and an `.other` form. */
export type PluralBase = {
  [K in MessageKey]: K extends `${infer B}.one` ? (`${B}.other` extends MessageKey ? B : never) : never;
}[MessageKey];

export type T = {
  (key: MessageKey, vars?: Vars): string;
  /** `{base}.one` or `{base}.other` by the locale's plural rules (`pluralForm`); `{n}` is filled with n. */
  n: (base: PluralBase, n: number, vars?: Vars) => string;
  locale: Locale;
};

const PLACEHOLDER = /\{(\w+)\}/g;

function fill(template: string, vars: Vars | undefined): string {
  if (!vars) return template;
  return template.replace(PLACEHOLDER, (whole, name: string) => (Object.hasOwn(vars, name) ? String(vars[name]) : whole));
}

export function translate(locale: Locale, key: MessageKey, vars?: Vars): string {
  return fill(DICTIONARIES[locale][key], vars);
}

/** Has the dictionary a message for this (runtime) string? For values read back from the API. */
export function hasMessage(key: string): key is MessageKey {
  return Object.hasOwn(en, key);
}

const RULES = new Map<Locale, Intl.PluralRules>();

/**
 * The dictionary form for a count: Intl.PluralRules of the locale, folded onto the two forms the
 * dictionaries carry ("one" for 1 in Italian and English; "many"/"few"/"zero" fall back to "other").
 */
export function pluralForm(locale: Locale, count: number): "one" | "other" {
  let rules = RULES.get(locale);
  if (!rules) {
    rules = new Intl.PluralRules(INTL_LOCALE[locale]);
    RULES.set(locale, rules);
  }
  return rules.select(count) === "one" ? "one" : "other";
}

/** A plural message in a locale outside a `T` (formatters): `{base}.one|other`, `{n}` filled. */
export function translatePlural(locale: Locale, base: PluralBase, count: number, vars?: Vars): string {
  return translate(locale, `${base}.${pluralForm(locale, count)}` as MessageKey, { n: count, ...vars });
}

export function makeT(locale: Locale = DEFAULT_LOCALE): T {
  const t = (key: MessageKey, vars?: Vars) => translate(locale, key, vars);
  const n = (base: PluralBase, count: number, vars?: Vars) => translatePlural(locale, base, count, vars);
  return Object.assign(t, { n, locale });
}
