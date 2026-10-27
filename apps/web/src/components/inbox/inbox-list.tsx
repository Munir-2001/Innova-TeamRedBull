"use client";

import { MessageSquareReplyIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState } from "@/components/data/empty-state";
import { StateDot } from "@/components/data/state";
import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import type { InboxItem } from "@/lib/api/schemas";
import { formatDay } from "@/lib/dates";
import { TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

const EVENT_LABEL: Record<string, string> = {
  question_or_info: "Question",
  partial_delivery: "Partial delivery proposal",
  anticipation: "Earlier delivery offer",
  new_delivery_date: "New date proposal",
  delay_notice: "Delay notice",
};

export function eventLabel(event: string): string {
  return EVENT_LABEL[event] ?? event.replaceAll("_", " ");
}

function ageTone(ageWd: number) {
  if (ageWd >= 3) return TONE_CLASS.late.text;
  return ageWd >= 1 ? TONE_CLASS.risk.text : "text-muted-foreground";
}

export function InboxList({ items, asOf }: { items: InboxItem[]; asOf: string }) {
  const href = useAsOfHref();
  const [replying, setReplying] = useState<InboxItem | null>(null);
  const [text, setText] = useState("");

  if (!items.length) {
    return (
      <div className="rounded-xl border bg-card shadow-xs">
        <EmptyState title="No supplier is waiting on us" description="Questions and proposals from suppliers appear here." />
      </div>
    );
  }

  return (
    <>
      <ul className="overflow-hidden rounded-xl border bg-card shadow-xs">
        {items.map((item) => {
          const latest = item.emails.at(-1);
          return (
            <li
              key={item.thread_id}
              className="grid grid-cols-[minmax(10rem,14rem)_minmax(0,1fr)_auto] items-start gap-4 border-b px-4 py-3 last:border-b-0"
            >
              <Link href={href(`/orders?scope=open&line=${item.line.key}`)} className="flex min-w-0 flex-col gap-0.5 hover:underline">
                <span className="inline-flex items-center gap-1.5 font-mono text-sm">
                  <StateDot state={item.line.state} />
                  {item.line.display}
                </span>
                <span className="truncate text-sm text-muted-foreground">{item.line.supplier.name ?? item.line.supplier.account}</span>
              </Link>
              <div className="flex min-w-0 flex-col gap-1">
                <span className="text-sm font-medium">
                  {latest ? eventLabel(latest.event_type) : "Message"}
                  {item.emails.length > 1 ? (
                    <span className="ml-2 font-normal text-muted-foreground">+{item.emails.length - 1} earlier</span>
                  ) : null}
                </span>
                <p className="line-clamp-2 text-sm text-muted-foreground">{latest?.summary ?? "—"}</p>
              </div>
              <div className="flex flex-col items-end gap-2">
                <span className={cn("text-sm tabular-nums whitespace-nowrap", ageTone(item.age_wd))}>
                  {item.age_wd} wd · {formatDay(item.since, asOf)}
                </span>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setReplying(item);
                    setText(item.suggested_reply.body);
                  }}
                >
                  <MessageSquareReplyIcon data-icon="inline-start" /> Suggested reply
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
      <Dialog open={replying !== null} onOpenChange={(open) => (open ? null : setReplying(null))}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Reply to {replying?.line.supplier.name ?? replying?.line.supplier.account}</DialogTitle>
            <DialogDescription>
              {replying?.line.display} · {replying?.suggested_reply.language.toUpperCase()} · edit before approving
            </DialogDescription>
          </DialogHeader>
          <Textarea aria-label="Reply" value={text} onChange={(e) => setText(e.target.value)} className="min-h-56 leading-relaxed" />
          <DialogFooter>
            <Button variant="ghost" onClick={() => setReplying(null)}>
              Cancel
            </Button>
            <Button
              onClick={() => {
                toast(`Reply approved for ${replying?.line.display}`, { description: "Preview — sending arrives in Phase 3." });
                setReplying(null);
              }}
            >
              Approve reply
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
