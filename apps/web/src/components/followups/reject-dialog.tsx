"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

export const REJECT_REASONS = [
  "Wrong trigger — nothing to chase",
  "Already handled by phone",
  "Supplier is closed",
  "Wrong supplier contact or language",
  "Other",
] as const;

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
            <DialogTitle>Reject draft</DialogTitle>
            <DialogDescription>{label}. The reason helps tune the triggers.</DialogDescription>
          </DialogHeader>
          <fieldset className="flex flex-col gap-1">
            <legend className="sr-only">Reason</legend>
            {REJECT_REASONS.map((r) => (
              <label
                key={r}
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent",
                  reason === r && "bg-accent",
                )}
              >
                <input type="radio" name="reason" value={r} checked={reason === r} onChange={() => setReason(r)} className="accent-primary" />
                {r}
              </label>
            ))}
          </fieldset>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="destructive">
              Reject
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
