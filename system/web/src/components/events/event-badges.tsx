"use client";

import { TriangleAlertIcon } from "lucide-react";

import { TonePill } from "@/components/data/state";
import { Badge } from "@/components/ui/badge";
import type { CustomerLinkSource, EventCard, PlannerGroup, Proposal, Urgency } from "@/lib/api/events";
import {
  GROUP_TONE,
  linkSourceLabel,
  plannerGroupLabel,
  proposalLabel,
  sourceBadge,
  URGENCY_TONE,
  urgencyLabel,
} from "@/lib/events";
import { useT } from "@/lib/i18n/client";
import { TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

/** Announced (the supplier's date) or Predicted (our estimate, with the late probability): outline tags. */
export function SourceBadge({ card, className }: { card: Pick<EventCard, "source" | "p_late">; className?: string }) {
  const t = useT();
  const { label, detail } = sourceBadge(card, t);
  return (
    <span className={cn("inline-flex items-center gap-1.5", className)}>
      <Badge variant="outline" className={cn("font-normal", card.source === "predicted" && "border-dashed")}>
        {label}
      </Badge>
      {detail ? <span className="text-xs text-muted-foreground">{detail}</span> : null}
    </span>
  );
}

export function UrgencyBadge({ urgency, className }: { urgency: Urgency; className?: string }) {
  const t = useT();
  const tone = URGENCY_TONE[urgency];
  return (
    <TonePill tone={tone} className={cn("w-[4.5rem] justify-center", className)}>
      <span aria-hidden className={cn("size-1.5 rounded-full", TONE_CLASS[tone].dot)} />
      {urgencyLabel(urgency, t)}
    </TonePill>
  );
}

/** Planner group (Late / Confirmed / Open question), decided by the agent's code from the dates. */
export function GroupBadge({ group, className }: { group: PlannerGroup; className?: string }) {
  const t = useT();
  const tone = GROUP_TONE[group];
  return (
    <TonePill tone={tone} className={className}>
      <span aria-hidden className={cn("size-1.5 rounded-full", TONE_CLASS[tone].dot)} />
      {plannerGroupLabel(group, t)}
    </TonePill>
  );
}

/** The proposed action: a filled chip, so it reads apart from the outline source tags. */
export function ActionBadge({ action, className }: { action: Proposal; className?: string }) {
  const t = useT();
  return (
    <Badge variant="secondary" className={cn("font-medium text-foreground", className)}>
      {proposalLabel(action, t)}
    </Badge>
  );
}

export function LinkSourceBadge({ source }: { source: CustomerLinkSource | null }) {
  const t = useT();
  if (!source) return null;
  return (
    <Badge variant="outline" className="font-normal text-muted-foreground">
      {linkSourceLabel(source, t)}
    </Badge>
  );
}

/** The email → PO link needs a planner check before anyone drafts or chases. */
export function LinkByHandBadge() {
  const t = useT();
  return (
    <TonePill tone="risk">
      <TriangleAlertIcon className="size-3" aria-hidden /> {t("today.linkByHand")}
    </TonePill>
  );
}
