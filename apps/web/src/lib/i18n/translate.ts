/** `t()`: message lookup with `{name}` placeholders, for server and client components alike. */
import { DEFAULT_LOCALE, type Locale } from "./config";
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
  /** `{base}.one` when n is 1, else `{base}.other`; `{n}` is filled with n. */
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

export function makeT(locale: Locale = DEFAULT_LOCALE): T {
  const t = (key: MessageKey, vars?: Vars) => translate(locale, key, vars);
  const n = (base: PluralBase, count: number, vars?: Vars) =>
    translate(locale, `${base}.${count === 1 ? "one" : "other"}` as MessageKey, { n: count, ...vars });
  return Object.assign(t, { n, locale });
}
