"use client";

import { CheckIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState } from "@/components/data/empty-state";
import { StateDot } from "@/components/data/state";
import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { Button } from "@/components/ui/button";
import type { FollowUp } from "@/lib/api/schemas";

import { removeDrafts, restoreDrafts } from "../followups/followups-board";

export function ApproveNow({ drafts }: { drafts: FollowUp[] }) {
  const [items, setItems] = useState(drafts);
  const href = useAsOfHref();

  function approve(d: FollowUp) {
    const { kept, removed } = removeDrafts(items, new Set([d.id]));
    setItems(kept);
    toast(`Approved ${d.line.display}`, {
      description: "Preview — not sent; saved from Phase 3.",
      action: { label: "Undo", onClick: () => setItems((cur) => restoreDrafts(cur, removed, drafts)) },
    });
  }

  if (!items.length) return <EmptyState title="Nothing to approve" className="py-10" />;
  return (
    <ul className="flex flex-col">
      {items.map((d) => (
        <li key={d.id} className="group/item flex items-center gap-3 border-b px-4 py-2.5 last:border-b-0">
          <StateDot state={d.line.state} />
          <Link href={href(`/followups?compose=${d.line.key}`)} className="flex min-w-0 flex-1 flex-col hover:underline-offset-4">
            <span className="text-sm font-medium">{d.trigger_label}</span>
            <span className="truncate text-xs text-muted-foreground">
              <span className="font-mono">{d.line.display}</span> · {d.line.supplier.name ?? d.line.supplier.account}
            </span>
          </Link>
          <span className="rounded border px-1 font-mono text-xs text-muted-foreground uppercase">{d.language}</span>
          <Button size="sm" onClick={() => approve(d)} aria-label={`Approve follow-up for ${d.line.display}`}>
            <CheckIcon data-icon="inline-start" /> Approve
          </Button>
        </li>
      ))}
    </ul>
  );
}
