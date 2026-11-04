"use client";

import { AlarmClockIcon, BanIcon } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n/client";

/** Snooze / do-not-chase are local previews until follow-ups persist (Phase 3). */
export function LineActions({ display, supplierLabel }: { display: string; supplierLabel: string }) {
  const t = useT();
  return (
    <div className="flex flex-wrap gap-2">
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          toast(t("lines.snoozed", { line: display }), {
            description: t("line.snoozePreview"),
            action: { label: t("lines.undo"), onClick: () => toast(t("lines.snoozeUndone")) },
          })
        }
      >
        <AlarmClockIcon data-icon="inline-start" /> {t("lines.snooze")}
      </Button>
      <Button
        variant="ghost"
        size="sm"
        onClick={() =>
          toast(t("line.dncMarked", { supplier: supplierLabel }), {
            description: t("line.dncPreview"),
            action: { label: t("lines.undo"), onClick: () => toast(t("line.dncUndone")) },
          })
        }
      >
        <BanIcon data-icon="inline-start" /> {t("line.markDnc")}
      </Button>
    </div>
  );
}
