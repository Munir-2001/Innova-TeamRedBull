"use client";

import { AlarmClockIcon, BanIcon, MailPlusIcon } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { Button } from "@/components/ui/button";

/** Snooze / do-not-chase are local previews until follow-ups persist (Phase 3). */
export function LineActions({ lineKey, display, supplierLabel }: { lineKey: string; display: string; supplierLabel: string }) {
  const href = useAsOfHref();
  return (
    <div className="flex flex-wrap gap-2">
      <Button render={<Link href={href(`/followups?compose=${lineKey}`)} />} nativeButton={false} size="sm">
        <MailPlusIcon data-icon="inline-start" /> Draft follow-up
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          toast(`Snoozed ${display} for 3 working days`, {
            description: "Preview — saved from Phase 3.",
            action: { label: "Undo", onClick: () => toast("Snooze undone") },
          })
        }
      >
        <AlarmClockIcon data-icon="inline-start" /> Snooze
      </Button>
      <Button
        variant="ghost"
        size="sm"
        onClick={() =>
          toast(`${supplierLabel} marked do-not-chase`, {
            description: "Preview — the do-not-chase list is edited in Settings.",
            action: { label: "Undo", onClick: () => toast("Do-not-chase undone") },
          })
        }
      >
        <BanIcon data-icon="inline-start" /> Mark do-not-chase
      </Button>
    </div>
  );
}
