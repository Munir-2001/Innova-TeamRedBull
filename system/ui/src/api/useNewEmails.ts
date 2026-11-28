// The "New" marks of Supplier follow-up and Confirmations: the emails the mail listener processed
// since the planner last opened the screen in this tab (else in the last NEW_WINDOW_HOURS before
// the newest arrival). Times are the listener's (server) clock, never the browser's. What the
// planner "has seen" (the newest arrival time shown on the last visit) is kept in memory only:
// no API data goes into browser storage (system/ui/README.md), so a reload falls back to the
// time window.
import { useCallback, useEffect, useMemo, useState } from "react";

import { api } from "./client";
import type { Arrival, ArrivalsResponse } from "./engine";
import { useLoad } from "./useLoad";

export const NEW_WINDOW_HOURS = 24;
export type NewScreen = "today" | "confirmations";

const EMPTY: Arrival[] = [];
const seen = new Map<NewScreen, string>();

/** An ISO time without a zone is the server's UTC. */
export function timeOf(iso: string): number {
  return Date.parse(/(?:[zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);
}

/** The newest arrival time of `items`, as the server wrote it; null when there is none. */
export function newestOf(items: Arrival[]): string | null {
  let best: string | null = null;
  for (const a of items) if (best === null || timeOf(a.received_at) > timeOf(best)) best = a.received_at;
  return best;
}

/** The email ids that count as new: arrived after `lastSeen`, or, on a first visit, within the window before the newest arrival. */
export function newEmailIds(items: Arrival[], lastSeen: string | null): Set<string> {
  const newest = newestOf(items);
  if (newest === null) return new Set();
  const isNew =
    lastSeen === null
      ? (a: Arrival) => timeOf(a.received_at) >= timeOf(newest) - NEW_WINDOW_HOURS * 3_600_000
      : (a: Arrival) => timeOf(a.received_at) > timeOf(lastSeen);
  return new Set(items.filter(isNew).map((a) => a.email_id));
}

export function readSeen(screen: NewScreen): string | null {
  return seen.get(screen) ?? null;
}

export function writeSeen(screen: NewScreen, time: string): void {
  const before = seen.get(screen);
  if (before === undefined || timeOf(time) > timeOf(before)) seen.set(screen, time);
}

/** Forget what was seen (tests; a sign-out reloads the page anyway). */
export function resetSeen(): void {
  seen.clear();
}

/** The email id of an engine item: the first part of its event key (`email_id|line|...`). */
export function emailIdOfEventKey(eventKey: string): string {
  return eventKey.split("|")[0] ?? "";
}

/**
 * `isNew(emailId)` for this screen and day. The marks are optional: without a listener, or when
 * the call fails, nothing is marked and the page works as before.
 */
export function useNewEmails(screen: NewScreen, asOf: string): (emailId: string) => boolean {
  // async: a synchronous throw becomes a failed load, never a crash of the page
  const arrivals = useLoad(`arrivals|${asOf}`, async () => api.arrivals(asOf));
  const [lastSeen] = useState(() => readSeen(screen)); // what was seen before this visit
  // a page test's mocked client may answer nothing at all: treat it as no listener
  const data = arrivals.state === "ok" ? (arrivals.data as ArrivalsResponse | undefined) : undefined;
  const items = data?.available ? data.items : EMPTY;
  const ids = useMemo(() => newEmailIds(items, lastSeen), [items, lastSeen]);
  useEffect(() => {
    const newest = newestOf(items);
    if (newest !== null) writeSeen(screen, newest);
  }, [items, screen]);
  return useCallback((emailId: string) => ids.has(emailId), [ids]);
}
