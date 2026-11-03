import "server-only";

import { cache } from "react";

import { api } from "@/lib/api/client";

/** Per-request dedupe: the layout and the page can ask for the same data once. */
export const getMeta = cache(() => api.meta());
/** Sidebar badges: one as_of, cheap enough for every page. */
export const getCounts = cache((asOf: string) => api.counts(asOf));
