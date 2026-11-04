"use client";

import { AlarmClockIcon, BanIcon, MailPlusIcon } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n/client";

/** Snooze / do-not-chase are local previews until follow-ups persist (Phase 3). */
export function LineActions({ lineKey, display, supplierLabel }: { lineKey: string; display: string; supplierLabel: string }) {
  const t = useT();
  const href = useAsOfHref();
  return (
    <div className="flex flex-wrap gap-2">
      <Button render={<Link href={href(`/followups?compose=${lineKey}`)} />} nativeButton={false} size="sm">
        <MailPlusIcon data-icon="inline-start" /> {t("lines.draft")}
      </Button>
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
