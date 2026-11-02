import { ArrowLeftIcon, TriangleAlertIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { Panel } from "@/components/data/panel";
import { AssistantPanel } from "@/components/events/assistant-panel";
import { ActionBadge, LinkByHandBadge, SourceBadge, UrgencyBadge } from "@/components/events/event-badges";
import { DecisionPanel } from "@/components/events/decision-panel";
import { DraftBox } from "@/components/events/draft-box";
import { ImpactTree } from "@/components/events/impact-tree";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { api, NotFoundError } from "@/lib/api/client";
import type { DecisionEntry, EventDetail } from "@/lib/api/events";
import { withAsOf } from "@/lib/asof";
import { formatDay, formatLongDay, formatTime } from "@/lib/dates";
import { isDemoParam, withDemo } from "@/lib/demo";
import {
  anyPlannerActionLabel,
  anyProposalLabel,
  buildImpactTree,
  countNodes,
  formatDays,
  formatPercent,
  isEventKey,
  marginText,
  MODE_LABEL,
  parseTodayFilters,
  poLineCode,
  proposalLabel,
} from "@/lib/events";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { cn } from "@/lib/utils";

export const metadata: Metadata = { title: "Delay event" };

const MODE_CHIPS: ChipDef[] = [
  {
    kind: "segmented",
    param: "mode",
    label: "Arrival mode",
    defaultValue: "announced",
    options: [
      { value: "announced", label: MODE_LABEL.announced },
      { value: "with_slip", label: MODE_LABEL.with_slip },
    ],
  },
];

function orDash(value: React.ReactNode | null | undefined): React.ReactNode {
  return value === null || value === undefined || value === "" ? "—" : value;
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="field-label">{label}</dt>
      <dd className="text-sm tabular-nums">{children}</dd>
    </div>
  );
}

function Summary({ item, asOf }: { item: EventDetail; asOf: string }) {
  const { event, arrival, predicted } = item;
  const estimate = item.source === "predicted" || arrival.estimated;
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border bg-card p-5 shadow-xs sm:grid-cols-3 lg:grid-cols-4">
      <Field label="PO line">
        <span className="font-mono">{poLineCode(event.po_line)}</span>
      </Field>
      <Field label="Item">
        <span className="font-mono">{orDash(event.item)}</span>
      </Field>
      <Field label="Supplier account">
        <span className="font-mono">{event.po_supplier}</span>
      </Field>
      <Field label="Quantity">{orDash(event.qty_used ?? event.po_qty)}</Field>
      <Field label="Original date">{arrival.d_original ? formatLongDay(arrival.d_original) : "—"}</Field>
      <Field label={item.source === "predicted" ? "Predicted arrival" : estimate ? "Expected arrival" : "Announced arrival"}>
        <span className="flex flex-col">
          {arrival.arrivals.length ? (
            arrival.arrivals.map((p, i) => (
              <span key={`${p.on}-${i}`}>
                {formatLongDay(p.on)}
                {arrival.arrivals.length > 1 ? <span className="text-muted-foreground"> · part {i + 1}, qty {p.qty}</span> : null}
              </span>
            ))
          ) : (
            "—"
          )}
          {estimate ? <span className="text-xs text-muted-foreground">our estimate{arrival.shift_days ? ` (+${arrival.shift_days} d added)` : ""}</span> : null}
        </span>
      </Field>
      <Field label="Delay">
        <span className={cn(arrival.delay_days && arrival.delay_days > 0 ? "text-late" : undefined)}>
          {arrival.delay_days === null ? "—" : formatDays(arrival.delay_days)}
        </span>
      </Field>
      <Field label="Link confidence">{item.link_confidence}</Field>
      {predicted ? (
        <>
          <Field label="p_late (our estimate)">{formatPercent(predicted.p_late)}</Field>
          <Field label="Expected slip">{predicted.expected_slip_days === null ? "—" : formatDays(predicted.expected_slip_days)}</Field>
          <Field label="Scored on">{formatDay(predicted.as_of, asOf)} · rank {predicted.rank}</Field>
          <Field label="Top reasons">{predicted.top_reasons.length ? predicted.top_reasons.join(", ") : "—"}</Field>
        </>
      ) : null}
    </dl>
  );
}

function ProposalBox({ item }: { item: EventDetail }) {
  const p = item.proposal;
  const s = item.impact.summary;
  return (
    <div className="flex flex-col gap-4 p-5">
      <div className="flex flex-wrap items-center gap-2">
        <UrgencyBadge urgency={p.urgency} />
        <span className="text-lg font-semibold tracking-tight first-letter:uppercase">{proposalLabel(p.action)}</span>
      </div>
      <p className="text-sm">{p.reason}</p>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
        <Field label="Customer lines late">
          <span className={cn(s.customer_lines_hit > 0 && "font-medium text-late")}>{s.customer_lines_hit}</span>
        </Field>
        <Field label="Worst margin">
          <span className={cn(s.worst_slack !== null && s.worst_slack < 0 && "font-medium text-late")}>{marginText(s.worst_slack)}</span>
        </Field>
        <Field label="Production orders hit">{s.prod_orders_hit}</Field>
        <Field label="Short qty">{s.short_qty}</Field>
        {p.partial_qty !== null && p.action === "ask_partial" ? (
          <Field label="Ask partial">
            qty {p.partial_qty}
            {p.partial_by ? ` by ${formatLongDay(p.partial_by)}` : ""}
          </Field>
        ) : null}
        <Field label="Priority">{p.priority.toFixed(2)}</Field>
      </dl>
      {p.trace.length ? (
        <div className="flex flex-col gap-1.5">
          <span className="field-label">Why</span>
          <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-muted-foreground">
            {p.trace.map((t, i) => (
              <li key={i}>{t}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function DraftSection({ item }: { item: EventDetail }) {
  if (item.link_by_hand) {
    return (
      <p className="flex items-start gap-2 p-5 text-sm">
        <TriangleAlertIcon className="mt-0.5 size-4 shrink-0 text-risk" aria-hidden />
        Link by hand first: the email → PO line link is not sure enough, so no draft is shown. Check the PO line before chasing.
      </p>
    );
  }
  const d = item.draft;
  if (!d || !d.drafted) {
    return <p className="p-5 text-sm text-muted-foreground">{d?.refused_reason ?? "No draft: this action needs no email to the supplier."}</p>;
  }
  return <DraftBox subject={d.subject} body={d.body} />;
}

function DecisionLog({ entries }: { entries: DecisionEntry[] }) {
  if (!entries.length) return <p className="px-5 py-4 text-sm text-muted-foreground">No decision logged for this item yet.</p>;
  return (
    <ol aria-label="Decision log" className="flex flex-col">
      {entries.map((e) => (
        <li key={e.id} className="flex flex-col gap-0.5 border-b px-5 py-2.5 text-sm last:border-b-0">
          <span>
            <span className="font-medium">{anyPlannerActionLabel(e.planner_action)}</span>
            <span className="text-muted-foreground">
              {" "}
              · proposal {anyProposalLabel(e.proposal)} · entry #{e.id} · {formatTime(e.at)} · {e.actor}
            </span>
          </span>
          {e.reason ? <span className="text-muted-foreground">“{e.reason}”</span> : null}
        </li>
      ))}
    </ol>
  );
}

export default async function EventPage({ params, searchParams }: PageProps<"/events/[key]">) {
  await requireAccess("/events");
  const { key } = await params;
  if (!isEventKey(key)) notFound();
  const raw = await searchParams;
  const { mode } = parseTodayFilters(raw);
  const { asOf, today } = await getAsOf();
  const notFoundOn404 = (error: unknown): never => {
    if (error instanceof NotFoundError) notFound();
    throw error;
  };
  const [item, links, decisions] = await Promise.all([
    api.event(asOf, key, mode).catch(notFoundOn404),
    api.eventLinks(asOf, key, mode).catch(notFoundOn404),
    api.eventDecisions(asOf, key).catch(notFoundOn404),
  ]);
  const tree = buildImpactTree(links.items);
  const back = withDemo(withAsOf(mode === "announced" ? "/" : `/?mode=${mode}`, asOf, today), isDemoParam(raw));

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <Link href={back} className="inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeftIcon className="size-3.5" /> Today
      </Link>

      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <UrgencyBadge urgency={item.proposal.urgency} />
            <SourceBadge card={{ source: item.source, p_late: item.predicted?.p_late ?? null }} />
            <ActionBadge action={item.proposal.action} />
            {item.link_by_hand ? <LinkByHandBadge /> : null}
          </div>
          <h2 className="text-2xl font-semibold tracking-tight">
            <span className="font-mono">{poLineCode(item.event.po_line)}</span>
            <span className="text-muted-foreground"> · {item.event.item ?? "—"}</span>
          </h2>
          <p className="text-sm text-muted-foreground">
            {item.source === "announced" ? "Supplier email of " : "Predicted-late list of "}
            {formatLongDay(item.as_of)}
            {item.source === "predicted" ? " — every date and number here is our estimate." : "."}
          </p>
        </div>
        <FilterChips chips={MODE_CHIPS} />
      </div>

      <Summary item={item} asOf={asOf} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <section className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs lg:self-start">
          <div className="flex h-12 items-center justify-between border-b px-5">
            <h2 className="text-sm font-semibold">Impact</h2>
            <span className="text-xs text-muted-foreground">{countNodes(tree)} demands</span>
          </div>
          <ImpactTree links={links.items} asOf={asOf} />
        </section>

        <div className="flex flex-col gap-6">
          <Panel title="Proposal">
            <ProposalBox item={item} />
          </Panel>
          <Panel title="Draft to the supplier">
            <DraftSection item={item} />
          </Panel>
          <Panel title="Assistant">
            <AssistantPanel key={`assistant-${key}-${asOf}-${mode}`} eventKey={key} asOf={asOf} mode={mode} defaultDate={item.arrival.d_original} />
          </Panel>
          <Panel title="Decision">
            <DecisionPanel key={`${key}-${asOf}-${mode}`} eventKey={key} asOf={asOf} mode={mode} />
          </Panel>
          <Panel title="Decision log">
            <DecisionLog entries={decisions.items} />
          </Panel>
        </div>
      </div>
    </div>
  );
}

