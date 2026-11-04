import "server-only";

import { cookies } from "next/headers";
import { cache } from "react";

import { LOCALE_COOKIE, resolveLocale, type Locale } from "./config";
import { makeT, type T } from "./translate";

/** The UI language of this request: the cookie set by the toggle, else Italian. */
export const getLocale = cache(async (): Promise<Locale> => resolveLocale((await cookies()).get(LOCALE_COOKIE)?.value));

export async function getT(): Promise<T> {
  return makeT(await getLocale());
}
