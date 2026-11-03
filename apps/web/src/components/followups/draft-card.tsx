"use client";

import { CheckIcon, PencilIcon, XIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import type { FollowUp } from "@/lib/api/schemas";
import { formatDate } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

import { StateDot } from "../data/state";

const PREVIEW_LINES = 3;

export function previewLines(body: string): string[] {
  return body
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .slice(0, PREVIEW_LINES);
}

export function DraftCard({
  draft,
  selected,
  focused,
  onSelect,
  onApprove,
  onEdit,
  onReject,
  readOnly = false,
}: {
  draft: FollowUp;
  /** Kept for callers; dates are shown absolute (dd/mm/yyyy), so it is not needed. */
  asOf?: string;
  selected?: boolean;
  focused?: boolean;
  onSelect?: (checked: boolean) => void;
  onApprove?: () => void;
  onEdit?: () => void;
  onReject?: () => void;
  readOnly?: boolean;
}) {
  const t = useT();
  const supplier = draft.line.supplier.name ?? draft.line.supplier.account;
  return (
    <article
      data-focused={focused || undefined}
      aria-label={`${draft.trigger_label}, ${draft.line.display}`}
      className={cn(
        "group/card flex gap-3 rounded-xl border bg-card p-5 shadow-xs transition-[border-color,box-shadow,background-color] duration-200 ease-out hover:border-foreground/15 hover:shadow-md",
        selected && "border-foreground/20 bg-muted/40",
        focused && "ring-2 ring-ring/40",
      )}
    >
      {onSelect ? (
        <Checkbox
          checked={selected}
          onCheckedChange={(v) => onSelect(Boolean(v))}
          aria-label={t("followups.selectDraft", { line: draft.line.display })}
          className="mt-0.5"
        />
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col gap-2.5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-sm font-semibold">{draft.trigger_label}</span>
          <span className="inline-flex items-center gap-1.5 font-mono text-sm">
            <StateDot state={draft.line.state} />
            {draft.line.display}
          </span>
          <span className="truncate text-sm text-muted-foreground">{supplier}</span>
          <span className="ml-auto flex items-center gap-2">
            <span className="inline-flex h-5 items-center rounded-md border px-1.5 text-[0.6875rem] font-medium text-muted-foreground uppercase" title={t("followups.threadLanguage")}>
              {draft.language}
            </span>
            <span className="font-mono text-xs text-muted-foreground tabular-nums">{formatDate(draft.created_on)}</span>
          </span>
        </div>
        <div className="rounded-lg bg-muted/50 px-3.5 py-2.5 text-sm text-muted-foreground">
          <p className="mb-1 font-medium text-foreground">{draft.subject}</p>
          {previewLines(draft.body).map((line, i) => (
            <p key={i} className="truncate">
              {line}
            </p>
          ))}
        </div>
        {readOnly ? null : (
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={onApprove}>
              <CheckIcon data-icon="inline-start" /> {t("followups.approve")}
            </Button>
            <Button size="sm" variant="outline" onClick={onEdit}>
              <PencilIcon data-icon="inline-start" /> {t("followups.edit")}
            </Button>
            <Button size="sm" variant="ghost" onClick={onReject}>
              <XIcon data-icon="inline-start" /> {t("followups.reject")}
            </Button>
            <span className="ml-auto hidden text-xs text-muted-foreground group-data-[focused]/card:inline">
              <kbd className="font-mono">A</kbd> {t("followups.keyApprove")} · <kbd className="font-mono">R</kbd> {t("followups.keyReject")} ·{" "}
              <kbd className="font-mono">E</kbd> {t("followups.keyEdit")}
            </span>
          </div>
        )}
      </div>
    </article>
  );
}
