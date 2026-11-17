"use client";

import { ArrowRightIcon, MailIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { nextIndex } from "@/components/table/data-table";
import { Button } from "@/components/ui/button";
import type { ArrivalMode, EventCard, Urgency } from "@/lib/api/events";
import {
  eventHref,
  groupByUrgency,
  groupHeader,
  marginText,
  PREDICTED_PREVIEW,
  localized,
  sourceLabel,
  splitBySource,
  supplierLateChip,
  URGENCY_TONE,
  urgencyLabel,
  type SourceFilter,
} from "@/lib/events";
import { formatDate, formatSignedDays } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { shortcutsBlocked } from "@/lib/shortcuts";
import { TONE_CLASS } from "@/lib/state";
import { cn } from "@/lib/utils";

import { ActionBadge, GroupBadge, LinkByHandBadge, SourceBadge } from "./event-badges";

/** Left edge of a row: the urgency at a glance (the group header names it). */
const URGENCY_EDGE: Record<Urgency, string> = {
  High: "border-l-late",
  Medium: "border-l-risk",
  Low: "border-l-transparent",
};

/** j/k move between the rows of every section, Enter opens (the focused row is a link). */
function useRowKeys(ref: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (shortcutsBlocked(event) || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key !== "j" && event.key !== "k") return;
      const target = event.target as HTMLElement | null;
      const onBody = target === document.body || target === document.documentElement;
      const root = ref.current;
      if (!root || (!onBody && !root.contains(target))) return;
      const links = [...root.querySelectorAll<HTMLAnchorElement>("a[data-row]")];
      const current = links.findIndex((l) => l === document.activeElement);
      const next = current === -1 ? 0 : nextIndex(current, event.key, links.length);
      if (next === null) return;
      event.preventDefault();
      links[next]?.focus();
      links[next]?.scrollIntoView({ block: "nearest" });
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [ref]);
}

/**
 * The day's items in two sections: the suppliers' emails first, always, then the predicted-late
 * lines (our estimate), the first few with "Show all". Inside a section, urgency groups keep the
 * API's ranking. The source filter hides the other section.
 */
export function TodayList({
  items,
  mode,
  source,
  filtered,
}: {
  items: EventCard[];
  mode: ArrivalMode;
  source: SourceFilter;
  /** an urgency or counter filter is on (changes the empty message) */
  filtered: boolean;
}) {
  const t = useT();
  const rootRef = useRef<HTMLDivElement>(null);
  const [showAll, setShowAll] = useState(false);
  useRowKeys(rootRef);
  const { announced, predicted } = splitBySource(items);
  const shown = showAll ? predicted : predicted.slice(0, PREDICTED_PREVIEW);

  return (
    <div ref={rootRef} className="flex flex-col">
      {source !== "predicted" ? (
        <TodaySection
          title={t("today.section.announced")}
          hint={t("today.section.announcedHint")}
          total={announced.length}
          items={announced}
          mode={mode}
          empty={
            <div className="flex items-center gap-3 px-5 py-6 text-sm">
              <MailIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
              <span className="flex flex-col gap-0.5">
                <span className="font-medium">{filtered ? t("today.noEmailsMatch") : t("today.noEmails")}</span>
                {filtered ? null : <span className="text-muted-foreground">{t("today.noEmailsHint")}</span>}
              </span>
            </div>
          }
        />
      ) : null}
      {source !== "announced" && predicted.length ? (
        <TodaySection
          title={t("today.section.predicted")}
          hint={t("today.section.predictedHint")}
          total={predicted.length}
          items={shown}
          all={predicted}
          mode={mode}
          footer={
            predicted.length > PREDICTED_PREVIEW ? (
              <div className="border-t px-5 py-2">
                <Button variant="ghost" className="pointer-coarse:h-9" aria-expanded={showAll} onClick={() => setShowAll((v) => !v)}>
                  {showAll ? t("today.showFewer") : t("today.showAll", { n: predicted.length })}
                </Button>
              </div>
            ) : null
          }
        />
      ) : null}
    </div>
  );
}

function TodaySection({
  title,
  hint,
  total,
  items,
  all = items,
  mode,
  empty,
  footer,
}: {
  title: string;
  hint: string;
  total: number;
  items: EventCard[];
  /** every row of the section (the shown `items` may be a preview) */
  all?: EventCard[];
  mode: ArrivalMode;
  empty?: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const t = useT();
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="flex flex-col border-b last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 bg-muted/40 px-5 pt-3 pb-2">
        <h3 id={headingId} className="text-sm font-semibold">
          {title} <span className="font-normal text-muted-foreground tabular-nums">· {total}</span>
        </h3>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      {items.length === 0
        ? empty
        : groupByUrgency(items, all).map((group) => (
            <UrgencyGroup
              key={group.urgency}
              urgency={group.urgency}
              items={group.items}
              total={group.total}
              mode={mode}
              label={urgencyLabel(group.urgency, t)}
            />
          ))}
      {footer}
    </section>
  );
}

function UrgencyGroup({
  urgency,
  items,
  total,
  mode,
  label,
}: {
  urgency: Urgency;
  items: EventCard[];
  total: number;
  mode: ArrivalMode;
  label: string;
}) {
  const t = useT();
  const tone = URGENCY_TONE[urgency];
  return (
    <div className="flex flex-col">
      <h4 className="flex items-center gap-1.5 border-y bg-background px-5 py-1 text-xs font-medium text-muted-foreground">
        <span aria-hidden className={cn("size-1.5 rounded-full", TONE_CLASS[tone].dot)} />
        <span className={cn("tabular-nums", urgency !== "Low" && TONE_CLASS[tone].text)}>{groupHeader(label, items.length, total, t)}</span>
      </h4>
      <ul aria-label={label} className="flex flex-col">
        {items.map((c) => (
          <TodayRow key={c.key} card={c} mode={mode} />
        ))}
      </ul>
    </div>
  );
}

function TodayRow({ card: c, mode }: { card: EventCard; mode: ArrivalMode }) {
  const t = useT();
  const href = useAsOfHref();
  const chip = supplierLateChip(c, t);
  return (
    <li className={cn("border-b border-l-2 last:border-b-0", URGENCY_EDGE[c.urgency])}>
      <Link
        data-row
        href={href(eventHref(c.key, mode))}
        className="group/row grid grid-cols-[minmax(0,1fr)] items-start gap-x-4 gap-y-1 px-5 py-3 text-sm outline-none transition-colors hover:bg-muted/60 focus-visible:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset sm:grid-cols-[minmax(0,1fr)_auto]"
      >
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {/* the urgency and source are shown by the group and section: said once for screen readers */}
            <span className="sr-only">{`${urgencyLabel(c.urgency, t)} · ${sourceLabel(c.source, t)} · `}</span>
            <span className="font-mono font-medium">{c.order_code}</span>
            <ActionBadge action={c.action} />
            {c.group ? <GroupBadge group={c.group} /> : null}
            <span className="text-muted-foreground">
              <span className="font-mono">{c.item ?? "—"}</span> · {t("today.supplier")} <span className="font-mono">{c.supplier}</span>
            </span>
            {chip ? (
              <span
                data-testid="supplier-late"
                title={chip.title}
                className={cn(
                  "rounded-sm border px-1.5 py-px text-xs tabular-nums",
                  c.supplier_poor ? "border-risk/40 font-medium text-risk" : "text-muted-foreground",
                )}
              >
                {chip.text}
              </span>
            ) : null}
            {c.source === "predicted" ? <SourceBadge card={c} /> : null}
            {c.link_by_hand ? <LinkByHandBadge /> : null}
          </div>
          {c.reason_line ? (
            <p data-testid="reason-line" className="text-xs text-foreground/90">
              {localized(c.reason_line, t)}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>
              <span className={cn("tabular-nums", c.customer_lines_hit > 0 && "font-medium text-late")}>{c.customer_lines_hit}</span>{" "}
              {t.n("today.customerLinesLate", c.customer_lines_hit)}
            </span>
            <span>
              {t("today.worstMargin")}{" "}
              <span className={cn("tabular-nums", c.worst_slack !== null && c.worst_slack < 0 && "font-medium text-late")}>
                {marginText(c.worst_slack, t)}
              </span>
            </span>
            <span className="tabular-nums">
              {c.source === "predicted" ? t("today.estArrival") : t("today.arrival")} {c.d_original ? formatDate(c.d_original) : "—"}
              {" → "}
              <span className="text-foreground">{c.new_arrival ? formatDate(c.new_arrival) : "—"}</span>
              {c.delay_days !== null && c.delay_days !== 0 ? ` (${formatSignedDays(c.delay_days, t.locale)})` : ""}
            </span>
          </div>
        </div>
        <ArrowRightIcon className="size-3.5 self-center text-muted-foreground transition-transform group-hover/row:translate-x-0.5 max-sm:hidden" aria-hidden />
      </Link>
    </li>
  );
}
