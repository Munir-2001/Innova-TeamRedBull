"use client";

import { AlarmClockIcon, ArrowUpRightIcon, MailPlusIcon } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { LineRow } from "@/lib/api/schemas";

const buttonClass =
  "flex size-7 items-center justify-center rounded-md text-muted-foreground transition-[color,background-color,transform] duration-150 hover:bg-accent hover:text-foreground active:scale-90 focus-visible:opacity-100";

/** Revealed on row hover / focus. Snooze is local until follow-ups persist (Phase 3). */
export function LineRowActions({ line }: { line: LineRow }) {
  const href = useAsOfHref();
  return (
    <div
      className="flex translate-x-1 justify-end gap-0.5 opacity-0 transition-[opacity,transform] duration-200 ease-out group-hover/row:translate-x-0 group-hover/row:opacity-100 group-data-[active]/row:translate-x-0 focus-within:translate-x-0 group-data-[active]/row:opacity-100 focus-within:opacity-100"
      onClick={(e) => e.stopPropagation()}
    >
      <Tooltip>
        <TooltipTrigger
          render={<Link href={href(`/followups?compose=${line.key}`)} className={buttonClass} aria-label={`Draft follow-up for ${line.display}`} />}
        >
          <MailPlusIcon className="size-4" strokeWidth={1.5} />
        </TooltipTrigger>
        <TooltipContent>Draft follow-up</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <button
              type="button"
              className={buttonClass}
              aria-label={`Snooze ${line.display}`}
              onClick={() =>
                toast(`Snoozed ${line.display} for 3 working days`, {
                  description: "Preview — snoozes are saved from Phase 3.",
                  action: { label: "Undo", onClick: () => toast("Snooze undone") },
                })
              }
            />
          }
        >
          <AlarmClockIcon className="size-4" strokeWidth={1.5} />
        </TooltipTrigger>
        <TooltipContent>Snooze</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={<Link href={href(`/orders/${line.key}`)} className={buttonClass} aria-label={`Open ${line.display} full page`} />}
        >
          <ArrowUpRightIcon className="size-4" strokeWidth={1.5} />
        </TooltipTrigger>
        <TooltipContent>Open full page</TooltipContent>
      </Tooltip>
    </div>
  );
}
