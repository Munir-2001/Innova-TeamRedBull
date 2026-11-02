"use client";

import { CheckIcon, PencilIcon, XIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { ArrivalMode, PlannerAction } from "@/lib/api/events";
import { formatTime } from "@/lib/dates";
import { decisionError, PLANNER_ACTION_LABEL, REASON_MAX } from "@/lib/events";

import { decideEvent } from "@/app/(app)/events/actions";

const ICONS: Record<PlannerAction, React.ReactNode> = {
  accept: <CheckIcon data-icon="inline-start" />,
  edit: <PencilIcon data-icon="inline-start" />,
  reject: <XIcon data-icon="inline-start" />,
};

/** Accept / Edit / Reject the proposal: one audit-log entry each, nothing sent. */
export function DecisionPanel({ eventKey, asOf, mode }: { eventKey: string; asOf: string; mode: ArrivalMode }) {
  const router = useRouter();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [logged, setLogged] = useState<{ action: PlannerAction; entryId: number; loggedAt: string } | null>(null);
  const [pending, startTransition] = useTransition();

  function decide(action: PlannerAction) {
    const invalid = decisionError(action, reason);
    if (invalid) {
      setError(invalid);
      return;
    }
    setError(null);
    startTransition(async () => {
      const result = await decideEvent({ key: eventKey, asOf, mode, action, reason });
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setLogged({ action, entryId: result.entryId, loggedAt: result.loggedAt });
      setReason("");
      router.refresh();
    });
  }

  return (
    <div className="flex flex-col gap-3 p-5">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="decision-reason">Reason</Label>
        <Textarea
          id="decision-reason"
          value={reason}
          maxLength={REASON_MAX}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Required to edit or reject"
          rows={2}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "decision-error" : undefined}
        />
      </div>
      <div className="flex flex-wrap gap-2">
        {(["accept", "edit", "reject"] as const).map((action) => (
          <Button
            key={action}
            size="sm"
            variant={action === "accept" ? "default" : action === "reject" ? "destructive" : "outline"}
            disabled={pending}
            onClick={() => decide(action)}
          >
            {ICONS[action]} {PLANNER_ACTION_LABEL[action]}
          </Button>
        ))}
      </div>
      {error ? (
        <p id="decision-error" role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {logged ? (
        <p role="status" className="text-sm text-muted-foreground">
          {PLANNER_ACTION_LABEL[logged.action]} logged · entry #{logged.entryId} at {formatTime(logged.loggedAt)}
        </p>
      ) : null}
      <p className="text-xs text-muted-foreground">Logged to the audit trail only. Nothing is sent and no ERP date changes.</p>
    </div>
  );
}
