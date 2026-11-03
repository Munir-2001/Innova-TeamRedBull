"use client";

import { TriangleAlertIcon } from "lucide-react";

import { TonePill } from "@/components/data/state";
import { Badge } from "@/components/ui/badge";
import type { CustomerLinkSource, EventCard, Proposal, Urgency } from "@/lib/api/events";
import { linkSourceLabel, proposalLabel, sourceBadge, URGENCY_TONE, urgencyLabel } from "@/lib/events";
import { useT } from "@/lib/i18n/client";
import { TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

/** Announced (the supplier's date) or Predicted (our estimate, with p_late). */
export function SourceBadge({ card, className }: { card: Pick<EventCard, "source" | "p_late">; className?: string }) {
  const t = useT();
  const { label, detail } = sourceBadge(card, t);
  return (
    <span className={cn("inline-flex items-center gap-1.5", className)}>
      <Badge variant={card.source === "announced" ? "secondary" : "outline"} className={card.source === "predicted" ? "border-dashed" : undefined}>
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

export function ActionBadge({ action, className }: { action: Proposal; className?: string }) {
  const t = useT();
  return (
    <Badge variant="outline" className={className}>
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
