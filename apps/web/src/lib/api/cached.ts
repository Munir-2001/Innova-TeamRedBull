import "server-only";

import { cache } from "react";

import { api } from "@/lib/api/client";

/** Per-request dedupe: the layout and the page can ask for the same data once. */
export const getMeta = cache(() => api.meta());
export const getToday = cache((asOf: string) => api.today(asOf));
/** Sidebar badges: one as_of, not the eight weeks of KPIs `/today` computes. */
export const getCounts = cache((asOf: string) => api.counts(asOf));
