import { TriangleAlertIcon } from "lucide-react";

import { TonePill } from "@/components/data/state";
import { Badge } from "@/components/ui/badge";
import type { CustomerLinkSource, EventCard, Proposal, Urgency } from "@/lib/api/events";
import { LINK_SOURCE_LABEL, proposalLabel, sourceBadge, URGENCY_TONE } from "@/lib/events";
import { TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

/** Announced (the supplier's date) or Predicted (our estimate, with p_late). */
export function SourceBadge({ card, className }: { card: Pick<EventCard, "source" | "p_late">; className?: string }) {
  const { label, detail } = sourceBadge(card);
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
  const tone = URGENCY_TONE[urgency];
  return (
    <TonePill tone={tone} className={cn("w-[4.5rem] justify-center", className)}>
      <span aria-hidden className={cn("size-1.5 rounded-full", TONE_CLASS[tone].dot)} />
      {urgency}
    </TonePill>
  );
}

export function ActionBadge({ action, className }: { action: Proposal; className?: string }) {
  return (
    <Badge variant="outline" className={className}>
      {proposalLabel(action)}
    </Badge>
  );
}

export function LinkSourceBadge({ source }: { source: CustomerLinkSource | null }) {
  if (!source) return null;
  return (
    <Badge variant="outline" className="font-normal text-muted-foreground">
      {LINK_SOURCE_LABEL[source]}
    </Badge>
  );
}

/** The email → PO link needs a planner check before anyone drafts or chases. */
export function LinkByHandBadge() {
  return (
    <TonePill tone="risk">
      <TriangleAlertIcon className="size-3" aria-hidden /> link by hand
    </TonePill>
  );
}
