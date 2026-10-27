"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { EmptyState } from "@/components/data/empty-state";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { FollowUp } from "@/lib/api/schemas";
import { shortcutsBlocked } from "@/lib/shortcuts";

import { Composer, type ComposerDraft } from "./composer";
import { DraftCard } from "./draft-card";
import { RejectDialog } from "./reject-dialog";

type Removed = { draft: FollowUp; index: number };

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
export function FollowupsBoard({
  initial,
  asOf,
  composeDraft,
}: {
  initial: FollowUp[];
  asOf: string;
  composeDraft?: ComposerDraft | null;
}) {
  const [items, setItems] = useState(initial);
  const boardRef = useRef<HTMLDivElement>(null);
  const router = useRouter();
  const params = useSearchParams();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [focus, setFocus] = useState(0);
  const [editing, setEditing] = useState<ComposerDraft | null>(composeDraft ?? null);
  const [editingId, setEditingId] = useState<string | null>(
    composeDraft && "id" in composeDraft ? String(composeDraft.id) : null,
  );
  const [rejecting, setRejecting] = useState<FollowUp | null>(null);

  function remove(ids: Set<string>, verb: string) {
    const { kept, removed } = removeDrafts(items, ids);
    if (!removed.length) return;
    setItems(kept);
    setSelected(new Set());
    setFocus((f) => Math.min(f, Math.max(0, kept.length - 1)));
    const what = removed.length === 1 ? removed[0].draft.line.display : `${removed.length} drafts`;
    toast(`${verb} ${what}`, {
      description: "Preview — not sent; approvals are saved from Phase 3.",
      action: { label: "Undo", onClick: () => setItems((current) => restoreDrafts(current, removed, initial)) },
    });
  }

  const approve = (d: FollowUp) => remove(new Set([d.id]), "Approved");
  function clearCompose() {
    if (!params.get("compose")) return;
    const next = new URLSearchParams(params.toString());
    next.delete("compose");
    const qs = next.toString();
    router.replace(qs ? `?${qs}` : window.location.pathname, { scroll: false });
  }
  const focused = items[Math.min(focus, items.length - 1)];
  const dialogOpen = editing !== null || rejecting !== null;

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (dialogOpen || shortcutsBlocked(event) || event.metaKey || event.ctrlKey || event.altKey) return;
      if (!focused) return;
      // Only act when the page itself or the board has focus — never steal keys from
      // the sidebar, the top bar or a focused button/link elsewhere.
      const target = event.target as HTMLElement | null;
      const onBody = target === document.body || target === document.documentElement;
      if (!onBody && !boardRef.current?.contains(target)) return;
      const key = event.key.toLowerCase();
      if (key === "j" || key === "k") {
        event.preventDefault();
        setFocus((f) => Math.max(0, Math.min(items.length - 1, f + (key === "j" ? 1 : -1))));
      } else if (key === "a") {
        event.preventDefault();
        approve(focused);
      } else if (key === "r") {
        event.preventDefault();
        setRejecting(focused);
      } else if (key === "e") {
        event.preventDefault();
        setEditingId(focused.id);
        setEditing(focused);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const allSelected = items.length > 0 && selected.size === items.length;
  return (
    <div ref={boardRef} className="flex flex-col gap-3">
      {items.length ? (
        <div className="flex h-9 items-center gap-3 px-1">
          <Checkbox
            checked={allSelected}
            indeterminate={selected.size > 0 && !allSelected}
            onCheckedChange={(v) => setSelected(v ? new Set(items.map((d) => d.id)) : new Set())}
            aria-label="Select all drafts"
          />
          <span className="text-sm text-muted-foreground">
            {selected.size ? `${selected.size} selected` : `${items.length} drafts · J/K to move, A approve, R reject`}
          </span>
          {selected.size ? (
            <Button size="sm" className="ml-auto" onClick={() => remove(selected, "Approved")}>
              Approve {selected.size}
            </Button>
          ) : null}
        </div>
      ) : (
        <div className="rounded-xl border bg-card shadow-xs">
          <EmptyState title="Nothing to approve" description="New drafts appear here when a trigger fires." />
        </div>
      )}
      {items.map((d, i) => (
        <div
          key={d.id}
          className="animate-rise"
          style={{ "--i": Math.min(i, 8) } as React.CSSProperties}
          onFocusCapture={() => setFocus(i)}
          onMouseDown={() => setFocus(i)}
        >
          <DraftCard
            draft={d}
            asOf={asOf}
            selected={selected.has(d.id)}
            focused={focused?.id === d.id}
            onSelect={(checked) =>
              setSelected((s) => {
                const next = new Set(s);
                if (checked) next.add(d.id);
                else next.delete(d.id);
                return next;
              })
            }
            onApprove={() => approve(d)}
            onEdit={() => {
              setEditingId(d.id);
              setEditing(d);
            }}
            onReject={() => setRejecting(d)}
          />
        </div>
      ))}

      {editing ? (
        <Composer
          key={editingId ?? "compose"}
          draft={editing}
          asOf={asOf}
          open
          onOpenChange={(open) => {
            if (!open) {
              setEditing(null);
              setEditingId(null);
              clearCompose();
            }
          }}
          onApprove={() => {
            if (editingId) remove(new Set([editingId]), "Approved");
            else toast(`Approved follow-up for ${editing.line.display}`, { description: "Preview — not sent." });
            setEditing(null);
            setEditingId(null);
            clearCompose();
          }}
        />
      ) : null}
      {rejecting ? (
        <RejectDialog
          open
          label={`${rejecting.trigger_label} · ${rejecting.line.display}`}
          onOpenChange={(open) => (open ? null : setRejecting(null))}
          onReject={(reason) => {
            remove(new Set([rejecting.id]), `Rejected (${reason.toLowerCase()})`);
            setRejecting(null);
          }}
        />
      ) : null}
    </div>
  );
}
