"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { removeDrafts, restoreDrafts } from "./draft-list";
import { approveFollowUp, approveMany, rejectFollowUp, undoFollowUp, type ActionResult } from "@/app/(app)/followups/actions";

import { EmptyState } from "@/components/data/empty-state";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { FollowUp } from "@/lib/api/schemas";
import { shortcutsBlocked } from "@/lib/shortcuts";

import { Composer, type ComposerDraft } from "./composer";
import { DraftCard } from "./draft-card";
import { RejectDialog } from "./reject-dialog";


const isActionable = (id: string) => /^\d+$/.test(id);
const SAVED_NOTE: Record<string, string> = {
  Approved: "Saved, logged and exported as .eml — v1 sends no email.",
  Rejected: "Saved and logged.",
};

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

  /** Optimistic: hide now, save in the background (queue drafts only), undo reverts both. */
  function remove(ids: Set<string>, verb: string, save?: (ids: string[]) => Promise<ActionResult>) {
    const { kept, removed } = removeDrafts(items, ids);
    if (!removed.length) return;
    setItems(kept);
    setSelected(new Set());
    setFocus((f) => Math.min(f, Math.max(0, kept.length - 1)));
    const restore = () => setItems((current) => restoreDrafts(current, removed, initial));
    const saved = removed.map((r) => r.draft.id).filter(isActionable);
    const pending =
      save && saved.length
        ? save(saved).then((result) => {
            if (!result.ok) {
              restore();
              toast.error(result.error);
            }
            return result.ok;
          })
        : Promise.resolve(false);
    const what = removed.length === 1 ? removed[0].draft.line.display : `${removed.length} drafts`;
    toast(`${verb} ${what}`, {
      description: saved.length ? SAVED_NOTE[verb.split(" ")[0]] ?? "Saved and logged." : "Preview — not saved.",
      action: {
        label: "Undo",
        onClick: () => {
          restore();
          void pending.then((ok) => (ok ? undoFollowUp(saved) : null)).then((r) => r && !r.ok && toast.error(r.error));
        },
      },
    });
  }

  const approve = (d: FollowUp) => remove(new Set([d.id]), "Approved", (ids) => approveFollowUp(ids[0]));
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
            <Button size="sm" className="ml-auto" onClick={() => remove(selected, "Approved", approveMany)}>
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
          onApprove={(edited) => {
            if (editingId) remove(new Set([editingId]), "Approved", (ids) => approveFollowUp(ids[0], edited));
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
            remove(new Set([rejecting.id]), `Rejected (${reason.toLowerCase()})`, (ids) => rejectFollowUp(ids[0], reason));
            setRejecting(null);
          }}
        />
      ) : null}
    </div>
  );
}
