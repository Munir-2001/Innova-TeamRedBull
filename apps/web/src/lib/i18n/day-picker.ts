import { it as dayPickerIt } from "react-day-picker/locale";

import type { Locale } from "./config";

/** The calendar's locale: Italian month and day names in IT; the library default (English) in EN. */
export function dayPickerLocale(locale: Locale): typeof dayPickerIt | undefined {
  return locale === "it" ? dayPickerIt : undefined;
}
