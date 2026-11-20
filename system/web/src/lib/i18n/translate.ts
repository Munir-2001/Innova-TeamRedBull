/** `t()`: message lookup with `{name}` placeholders. */
import { DEFAULT_LOCALE, type Locale } from "./config";
import { en, type MessageKey, type Messages } from "./en";
import { it } from "./it";

export type { MessageKey } from "./en";

const DICTIONARIES: Record<Locale, Messages> = { it, en };

export type Vars = Readonly<Record<string, string | number>>;

export type T = {
  (key: MessageKey, vars?: Vars): string;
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

export function makeT(locale: Locale = DEFAULT_LOCALE): T {
  const t = (key: MessageKey, vars?: Vars) => translate(locale, key, vars);
  return Object.assign(t, { locale });
}
