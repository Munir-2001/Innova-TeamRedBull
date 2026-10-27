import "server-only";

import { headers } from "next/headers";
import { cache } from "react";

import { resolveAsOf, todayInRome } from "@/lib/asof";

export const AS_OF_HEADER = "x-innova-as-of";
export const PATH_HEADER = "x-innova-path";

export type AsOfContext = { asOf: string; today: string; replay: boolean };

/** as_of for this request (set by the proxy from ?as_of=), validated; defaults to today. */
export const getAsOf = cache(async (): Promise<AsOfContext> => {
  const today = todayInRome();
  const asOf = resolveAsOf((await headers()).get(AS_OF_HEADER), today);
  return { asOf, today, replay: asOf !== today };
});
