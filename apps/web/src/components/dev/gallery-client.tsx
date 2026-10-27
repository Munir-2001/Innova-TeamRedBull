"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Composer } from "@/components/followups/composer";
import { DraftCard } from "@/components/followups/draft-card";
import { LinesTable } from "@/components/lines/lines-table";
import { useShell } from "@/components/shell/shell-context";
import { Button } from "@/components/ui/button";
import type { FollowUp, LineRow } from "@/lib/api/schemas";

export function GalleryTable({ lines, asOf }: { lines: LineRow[]; asOf: string }) {
  return <LinesTable lines={lines} asOf={asOf} maxHeight="260px" />;
}

export function GalleryDrafts({ drafts, asOf }: { drafts: FollowUp[]; asOf: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex flex-col gap-3">
      <DraftCard
        draft={drafts[0]}
        asOf={asOf}
        focused
        onSelect={() => undefined}
        onApprove={() => toast("Approved (gallery)", { action: { label: "Undo", onClick: () => undefined } })}
        onEdit={() => setOpen(true)}
        onReject={() => toast("Rejected (gallery)")}
      />
      <DraftCard draft={drafts[1]} asOf={asOf} readOnly />
      <Composer draft={drafts[0]} asOf={asOf} open={open} onOpenChange={setOpen} onApprove={() => setOpen(false)} />
    </div>
  );
}

export function GalleryActions() {
  const { setPaletteOpen } = useShell();
  return (
    <div className="flex flex-wrap gap-2">
      <Button onClick={() => setPaletteOpen(true)}>Open command palette (⌘K)</Button>
      <Button variant="outline" onClick={() => toast("Snoozed 25/00398·10", { action: { label: "Undo", onClick: () => undefined } })}>
        Toast with undo
      </Button>
      <Button variant="ghost">Ghost</Button>
      <Button variant="destructive">Destructive</Button>
    </div>
  );
}
