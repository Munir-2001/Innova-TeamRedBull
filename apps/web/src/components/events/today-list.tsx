"use client";

import { ArrowRightIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";

import { useAsOfHref } from "@/components/shell/use-as-of-href";
import { nextIndex } from "@/components/table/data-table";
import type { ArrivalMode, EventCard } from "@/lib/api/events";
import { eventHref, marginText, sourceLabel, urgencyLabel } from "@/lib/events";
import { formatDate, formatSignedDays } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { shortcutsBlocked } from "@/lib/shortcuts";
import { cn } from "@/lib/utils";

import { ActionBadge, LinkByHandBadge, SourceBadge, UrgencyBadge } from "./event-badges";

/** The day's items in the API's ranking. j/k move, Enter opens (the focused row is a link). */
export function TodayList({ items, mode }: { items: EventCard[]; mode: ArrivalMode }) {
  const t = useT();
  const href = useAsOfHref();
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (shortcutsBlocked(event) || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key !== "j" && event.key !== "k") return;
      const target = event.target as HTMLElement | null;
      const onBody = target === document.body || target === document.documentElement;
      const list = listRef.current;
      if (!list || (!onBody && !list.contains(target))) return;
      const links = [...list.querySelectorAll<HTMLAnchorElement>("a[data-row]")];
      const current = links.findIndex((l) => l === document.activeElement);
      const next = current === -1 ? 0 : nextIndex(current, event.key, links.length);
      if (next === null) return;
      event.preventDefault();
      links[next]?.focus();
      links[next]?.scrollIntoView({ block: "nearest" });
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <ul ref={listRef} aria-label={t("today.items")} className="flex flex-col">
      {items.map((c) => (
        <li key={c.key} className="border-b last:border-b-0">
          <Link
            data-row
            href={href(eventHref(c.key, mode))}
            aria-label={`${urgencyLabel(c.urgency, t)} · ${sourceLabel(c.source, t)} · ${c.order_code}`}
            className="group/row grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-4 sm:grid-cols-[auto_minmax(0,1fr)_auto] gap-y-1 px-5 py-3 text-sm outline-none transition-colors hover:bg-muted/60 focus-visible:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset"
          >
            <UrgencyBadge urgency={c.urgency} className="mt-0.5" />
            <div className="flex min-w-0 flex-col gap-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-mono font-medium">{c.order_code}</span>
                <span className="text-muted-foreground">
                  <span className="font-mono">{c.item ?? "—"}</span> · {t("today.supplier")} <span className="font-mono">{c.supplier}</span>
                </span>
                <SourceBadge card={c} />
                {c.link_by_hand ? <LinkByHandBadge /> : null}
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                <span>
                  <span className={cn("tabular-nums", c.customer_lines_hit > 0 && "font-medium text-late")}>{c.customer_lines_hit}</span>{" "}
                  {t(c.customer_lines_hit === 1 ? "today.customerLinesLate.one" : "today.customerLinesLate.other")}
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
            <span className="col-start-2 flex items-center gap-2 sm:col-start-auto sm:self-center">
              <ActionBadge action={c.action} />
              <ArrowRightIcon className="size-3.5 text-muted-foreground transition-transform group-hover/row:translate-x-0.5" aria-hidden />
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
