"use client";

import {
  ChevronDownIcon,
  DatabaseIcon,
  MailIcon,
  MailOpenIcon,
  PackageCheckIcon,
} from "lucide-react";
import { useState } from "react";

import type { Confidence, EmailBody, TimelineEntry } from "@/lib/api/schemas";
import { formatDay, formatTime } from "@/lib/dates";
import { cn } from "@/lib/utils";

const CONFIDENCE_CLASS: Record<Confidence, string> = {
  high: "tint-ok",
  medium: "tint-wait",
  low: "tint-risk",
};

function EntryIcon({ entry }: { entry: TimelineEntry }) {
  const props = { className: "size-3.5", strokeWidth: 1.5, "aria-hidden": true } as const;
  if (entry.kind === "erp") return entry.event === "receipt" ? <PackageCheckIcon {...props} /> : <DatabaseIcon {...props} />;
  return entry.kind === "email_in" ? <MailOpenIcon {...props} /> : <MailIcon {...props} />;
}

type BodyState = { status: "idle" | "loading" | "error" } | { status: "ready"; email: EmailBody };

/** Merged ERP + email events, newest last. Email text is fetched only on expand. */
export function TimelineFeed({ entries, asOf }: { entries: TimelineEntry[]; asOf: string }) {
  return (
    <ol className="relative flex flex-col">
      {entries.map((entry, index) => (
        <TimelineItem key={entry.id} entry={entry} asOf={asOf} last={index === entries.length - 1} />
      ))}
    </ol>
  );
}

function TimelineItem({ entry, asOf, last }: { entry: TimelineEntry; asOf: string; last: boolean }) {
  const [open, setOpen] = useState(false);
  const [body, setBody] = useState<BodyState>({ status: "idle" });
  const day = entry.at.slice(0, 10);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (!next || body.status === "ready" || entry.email_id === null) return;
    setBody({ status: "loading" });
    try {
      const response = await fetch(`/api/emails/${entry.email_id}?as_of=${asOf}`);
      if (!response.ok) throw new Error(String(response.status));
      setBody({ status: "ready", email: (await response.json()) as EmailBody });
    } catch {
      setBody({ status: "error" });
    }
  }

  return (
    <li className="relative flex gap-3 pb-4">
      {!last ? <span aria-hidden className="absolute top-7 bottom-0 left-[13px] w-px bg-border" /> : null}
      <span
        className={cn(
          "z-0 flex size-7 shrink-0 items-center justify-center rounded-full border bg-card shadow-xs",
          entry.kind === "email_in" && "text-primary",
        )}
      >
        <EntryIcon entry={entry} />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1 pt-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className="text-sm font-medium">{entry.title}</span>
          <time dateTime={entry.at} className="text-xs text-muted-foreground tabular-nums">
            {formatDay(day, asOf)}
            {entry.kind !== "erp" ? ` · ${formatTime(entry.at)}` : ""}
          </time>
          {entry.confidence ? (
            <span className={cn("rounded px-1.5 text-xs", CONFIDENCE_CLASS[entry.confidence])} title="Email ↔ PO link confidence">
              link {entry.confidence}
            </span>
          ) : null}
        </div>
        {entry.summary && entry.summary !== entry.title ? <p className="text-sm text-muted-foreground">{entry.summary}</p> : null}
        {entry.email_id !== null ? (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={open}
            className="inline-flex w-fit items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <ChevronDownIcon className={cn("size-3.5 transition-transform", open && "rotate-180")} />
            {open ? "Hide email" : "Show email"}
          </button>
        ) : null}
        {open ? (
          <div className="mt-1 rounded-md border bg-muted/40 p-3 text-sm">
            {body.status === "loading" ? <span className="text-muted-foreground">Loading…</span> : null}
            {body.status === "error" ? <span className="text-late">Could not load this email.</span> : null}
            {body.status === "ready" ? (
              <>
                <p className="mb-2 font-medium">{body.email.subject}</p>
                <p className="font-sans whitespace-pre-wrap text-muted-foreground">{body.email.body}</p>
              </>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  );
}
