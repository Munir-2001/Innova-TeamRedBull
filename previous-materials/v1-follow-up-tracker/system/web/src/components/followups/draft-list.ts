import type { FollowUp } from "@/lib/api/schemas";

export type Removed = { draft: FollowUp; index: number };

/** Removes items from a list immutably and returns how to put them back. */
export function removeDrafts(items: FollowUp[], ids: Set<string>): { kept: FollowUp[]; removed: Removed[] } {
  const removed: Removed[] = [];
  const kept = items.filter((d, index) => {
    if (!ids.has(d.id)) return true;
    removed.push({ draft: d, index });
    return false;
  });
  return { kept, removed };
}

/**
 * Puts removed drafts back. With `order` (the original list) items keep their original
 * relative order whatever the sequence of undos; without it, the saved indexes are used.
 */
export function restoreDrafts(items: FollowUp[], removed: Removed[], order?: readonly FollowUp[]): FollowUp[] {
  const present = new Set(items.map((d) => d.id));
  const back = removed.filter(({ draft }) => !present.has(draft.id));
  if (order) {
    const wanted = new Set([...present, ...back.map((r) => r.draft.id)]);
    const byId = new Map([...items, ...back.map((r) => r.draft)].map((d) => [d.id, d]));
    return order.filter((d) => wanted.has(d.id)).map((d) => byId.get(d.id) ?? d);
  }
  const next = [...items];
  [...back].sort((a, b) => a.index - b.index).forEach(({ draft, index }) => next.splice(Math.min(index, next.length), 0, draft));
  return next;
}

/**
 * Optimistic approve/reject with undo. Phase 0.5: decisions live only in this view —
 * approvals persist with the audit log in Phase 3.
 */
