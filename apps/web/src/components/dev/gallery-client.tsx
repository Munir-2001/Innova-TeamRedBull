"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Composer } from "@/components/followups/composer";
import { DraftCard } from "@/components/followups/draft-card";
import { LinesTable } from "@/components/lines/lines-table";
import { useShell } from "@/components/shell/shell-context";
import { Button } from "@/components/ui/button";
import type { FollowUp, LineRow } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";

export function GalleryTable({ lines, asOf }: { lines: LineRow[]; asOf: string }) {
  return <LinesTable lines={lines} asOf={asOf} maxHeight="260px" />;
}

export function GalleryDrafts({ drafts, asOf }: { drafts: FollowUp[]; asOf: string }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  return (
    <div className="flex flex-col gap-3">
      <DraftCard
        draft={drafts[0]}
        asOf={asOf}
        focused
        onSelect={() => undefined}
        onApprove={() => toast(t("dev.approved"), { action: { label: t("dev.undo"), onClick: () => undefined } })}
        onEdit={() => setOpen(true)}
        onReject={() => toast(t("dev.rejected"))}
      />
      <DraftCard draft={drafts[1]} asOf={asOf} readOnly />
      <Composer draft={drafts[0]} asOf={asOf} open={open} onOpenChange={setOpen} onApprove={() => setOpen(false)} />
    </div>
  );
}

export function GalleryActions() {
  const t = useT();
  const { setPaletteOpen } = useShell();
  return (
    <div className="flex flex-wrap gap-2">
      <Button onClick={() => setPaletteOpen(true)}>{t("dev.openPalette")}</Button>
      <Button variant="outline" onClick={() => toast(t("dev.snoozed"), { action: { label: t("dev.undo"), onClick: () => undefined } })}>
        {t("dev.toastUndo")}
      </Button>
      <Button variant="ghost">{t("dev.ghost")}</Button>
      <Button variant="destructive">{t("dev.destructive")}</Button>
    </div>
  );
}
