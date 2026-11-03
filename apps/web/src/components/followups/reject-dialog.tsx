"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useT } from "@/lib/i18n/client";
import type { MessageKey } from "@/lib/i18n/translate";
import { cn } from "@/lib/utils";

export const REJECT_REASONS = [
  "Wrong trigger — nothing to chase",
  "Already handled by phone",
  "Supplier is closed",
  "Wrong supplier contact or language",
  "Other",
] as const;

/** The reasons stay stored in English (machine values); the dialog shows their label. */
const REASON_KEY: Record<(typeof REJECT_REASONS)[number], MessageKey> = {
  "Wrong trigger — nothing to chase": "followups.reason.wrongTrigger",
  "Already handled by phone": "followups.reason.phone",
  "Supplier is closed": "followups.reason.closed",
  "Wrong supplier contact or language": "followups.reason.contact",
  Other: "followups.reason.other",
};

export function rejectReasonLabel(reason: string, t: (key: MessageKey) => string): string {
  return Object.hasOwn(REASON_KEY, reason) ? t(REASON_KEY[reason as (typeof REJECT_REASONS)[number]]) : reason;
}

export function RejectDialog({
  open,
  onOpenChange,
  onReject,
  label,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onReject: (reason: string) => void;
  label: string;
}) {
  const t = useT();
  const [reason, setReason] = useState<string>(REJECT_REASONS[0]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            onReject(reason);
          }}
        >
          <DialogHeader>
            <DialogTitle>{t("followups.rejectTitle")}</DialogTitle>
            <DialogDescription>{t("followups.rejectHint", { label })}</DialogDescription>
          </DialogHeader>
          <fieldset className="flex flex-col gap-1">
            <legend className="sr-only">{t("followups.reason")}</legend>
            {REJECT_REASONS.map((r) => (
              <label
                key={r}
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent",
                  reason === r && "bg-accent",
                )}
              >
                <input type="radio" name="reason" value={r} checked={reason === r} onChange={() => setReason(r)} className="accent-primary" />
                {rejectReasonLabel(r, t)}
              </label>
            ))}
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" variant="destructive">
              {t("followups.reject")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
