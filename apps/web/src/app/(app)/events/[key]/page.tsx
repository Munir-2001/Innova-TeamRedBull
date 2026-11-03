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
import { DRAFT_LANGUAGES, type ArrivalMode, type DecisionEntry, type EventDetail, type SupplierDraft } from "@/lib/api/events";
import { defaultDraftLanguage } from "@/lib/drafts";
import type { Locale } from "@/lib/i18n/config";
import { withAsOf } from "@/lib/asof";
import { formatDate, formatFixed, formatNumber, formatPercent, formatSignedDays, formatTime } from "@/lib/format";
import { isDemoParam, withDemo } from "@/lib/demo";
import {
  anyPlannerActionLabel,
  anyProposalLabel,
  buildImpactTree,
  countNodes,
  isEventKey,
  marginText,
  modeLabel,
  parseTodayFilters,
  poLineCode,
  proposalLabel,
} from "@/lib/events";
import { getT } from "@/lib/i18n/server";
import type { T } from "@/lib/i18n/translate";
import { getAsOf } from "@/lib/request-context";
import { requireAccess } from "@/lib/session";
import { cn } from "@/lib/utils";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.event") };
}

function modeChips(t: T): ChipDef[] {
  return [
    {
      kind: "segmented",
      param: "mode",
      label: t("today.arrivalMode"),
      defaultValue: "announced",
      options: [
        { value: "announced", label: modeLabel("announced", t) },
        { value: "with_slip", label: modeLabel("with_slip", t) },
      ],
    },
  ];
}

function qty(value: number | null | undefined, t: T): string | null {
  return value === null || value === undefined ? null : formatNumber(value, t.locale);
}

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

function Summary({ item, t }: { item: EventDetail; t: T }) {
  const { event, arrival, predicted } = item;
  const estimate = item.source === "predicted" || arrival.estimated;
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border bg-card p-5 shadow-xs sm:grid-cols-3 lg:grid-cols-4">
      <Field label={t("event.poLine")}>
        <span className="font-mono">{poLineCode(event.po_line)}</span>
      </Field>
      <Field label={t("event.item")}>
        <span className="font-mono">{orDash(event.item)}</span>
      </Field>
      <Field label={t("event.supplierAccount")}>
        <span className="font-mono">{event.po_supplier}</span>
      </Field>
      <Field label={t("event.quantity")}>{orDash(qty(event.qty_used ?? event.po_qty, t))}</Field>
      <Field label={t("event.originalDate")}>{arrival.d_original ? formatDate(arrival.d_original) : "—"}</Field>
      <Field label={t(item.source === "predicted" ? "event.predictedArrival" : estimate ? "event.expectedArrival" : "event.announcedArrival")}>
        <span className="flex flex-col">
          {arrival.arrivals.length ? (
            arrival.arrivals.map((p, i) => (
              <span key={`${p.on}-${i}`}>
                {formatDate(p.on)}
                {arrival.arrivals.length > 1 ? <span className="text-muted-foreground"> · {t("event.part", { i: i + 1, qty: formatNumber(p.qty, t.locale) })}</span> : null}
              </span>
            ))
          ) : (
            "—"
          )}
          {estimate ? <span className="text-xs text-muted-foreground">{t("common.ourEstimate")}{arrival.shift_days ? ` ${t("event.shiftAdded", { n: formatNumber(arrival.shift_days, t.locale) })}` : ""}</span> : null}
        </span>
      </Field>
      <Field label={t("event.delay")}>
        <span className={cn(arrival.delay_days && arrival.delay_days > 0 ? "text-late" : undefined)}>
          {arrival.delay_days === null ? "—" : formatSignedDays(arrival.delay_days, t.locale)}
        </span>
      </Field>
      <Field label={t("event.linkConfidence")}>{item.link_confidence}</Field>
      {predicted ? (
        <>
          <Field label={t("event.pLate")}>{formatPercent(predicted.p_late, t.locale)}</Field>
          <Field label={t("event.expectedSlip")}>{predicted.expected_slip_days === null ? "—" : formatSignedDays(predicted.expected_slip_days, t.locale)}</Field>
          <Field label={t("event.scoredOn")}>{formatDate(predicted.as_of)} · {t("event.rank", { n: predicted.rank })}</Field>
          <Field label={t("event.topReasons")}>{predicted.top_reasons.length ? predicted.top_reasons.join(", ") : "—"}</Field>
        </>
      ) : null}
    </dl>
  );
}

function ProposalBox({ item, t }: { item: EventDetail; t: T }) {
  const p = item.proposal;
  const s = item.impact.summary;
  return (
    <div className="flex flex-col gap-4 p-5">
      <div className="flex flex-wrap items-center gap-2">
        <UrgencyBadge urgency={p.urgency} />
        <span className="text-lg font-semibold tracking-tight first-letter:uppercase">{proposalLabel(p.action, t)}</span>
      </div>
      <p className="text-sm">{p.reason}</p>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
        <Field label={t("event.customerLinesLate")}>
          <span className={cn(s.customer_lines_hit > 0 && "font-medium text-late")}>{s.customer_lines_hit}</span>
        </Field>
        <Field label={t("event.worstMargin")}>
          <span className={cn(s.worst_slack !== null && s.worst_slack < 0 && "font-medium text-late")}>{marginText(s.worst_slack, t)}</span>
        </Field>
        <Field label={t("event.prodOrdersHit")}>{s.prod_orders_hit}</Field>
        <Field label={t("event.shortQty")}>{formatNumber(s.short_qty, t.locale)}</Field>
        {p.partial_qty !== null && p.action === "ask_partial" ? (
          <Field label={t("event.askPartial")}>
            {t("event.partialQty", { qty: formatNumber(p.partial_qty, t.locale) })}
            {p.partial_by ? t("event.partialBy", { date: formatDate(p.partial_by) }) : ""}
          </Field>
        ) : null}
        <Field label={t("event.priority")}>{formatFixed(p.priority, t.locale, 2)}</Field>
      </dl>
      {p.trace.length ? (
        <div className="flex flex-col gap-1.5">
          <span className="field-label">{t("event.why")}</span>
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

function DraftSection({
  item,
  drafts,
  t,
  mode,
  asOf,
}: {
  item: EventDetail;
  drafts: Partial<Record<Locale, SupplierDraft>>;
  t: T;
  mode: ArrivalMode;
  asOf: string;
}) {
  if (item.link_by_hand) {
    return (
      <p className="flex items-start gap-2 p-5 text-sm">
        <TriangleAlertIcon className="mt-0.5 size-4 shrink-0 text-risk" aria-hidden />
        {t("event.linkByHandFirst")}
      </p>
    );
  }
  if (item.proposal.action === "accept") {
    return <p className="p-5 text-sm text-muted-foreground">{t("event.noDraft")}</p>;
  }
  return (
    <DraftBox
      drafts={drafts}
      defaultLanguage={defaultDraftLanguage(t.locale)}
      eventKey={item.key}
      asOf={asOf}
      mode={mode}
    />
  );
}

function DecisionLog({ entries, t }: { entries: DecisionEntry[]; t: T }) {
  if (!entries.length) return <p className="px-5 py-4 text-sm text-muted-foreground">{t("event.noDecision")}</p>;
  return (
    <ol aria-label={t("event.decisionLog")} className="flex flex-col">
      {entries.map((e) => (
        <li key={e.id} className="flex flex-col gap-0.5 border-b px-5 py-2.5 text-sm last:border-b-0">
          <span>
            <span className="font-medium">{anyPlannerActionLabel(e.planner_action, t)}</span>
            <span className="text-muted-foreground">
              {" "}
              · {t("event.logProposal", { proposal: anyProposalLabel(e.proposal, t) })} · {t("event.logEntry", { id: e.id })} · {formatTime(e.at, t.locale)} · {e.actor}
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
  const t = await getT();
  const notFoundOn404 = (error: unknown): never => {
    if (error instanceof NotFoundError) notFound();
    throw error;
  };
  const [item, links, decisions] = await Promise.all([
    api.event(asOf, key, mode).catch(notFoundOn404),
    api.eventLinks(asOf, key, mode).catch(notFoundOn404),
    api.eventDecisions(asOf, key).catch(notFoundOn404),
  ]);
  // both languages up front: the switch in the draft box is instant (drafts only, never sent)
  const wantsDraft = !item.link_by_hand && item.proposal.action !== "accept";
  const draftList = wantsDraft
    ? await Promise.all(DRAFT_LANGUAGES.map((lang) => api.eventDraft(asOf, key, mode, lang).catch(notFoundOn404)))
    : [];
  const drafts: Partial<Record<Locale, SupplierDraft>> = Object.fromEntries(draftList.map((d) => [d.language, d]));
  const tree = buildImpactTree(links.items);
  const back = withDemo(withAsOf(mode === "announced" ? "/" : `/?mode=${mode}`, asOf, today), isDemoParam(raw));

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <Link href={back} className="inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeftIcon className="size-3.5" /> {t("event.back")}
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
            {t(item.source === "announced" ? "event.emailOf" : "event.predictedOf", { date: formatDate(item.as_of) })}
          </p>
        </div>
        <FilterChips chips={modeChips(t)} />
      </div>

      <Summary item={item} t={t} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
        <section className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs lg:self-start">
          <div className="flex h-12 items-center justify-between border-b px-5">
            <h2 className="text-sm font-semibold">{t("event.impact")}</h2>
            <span className="text-xs text-muted-foreground">{t("event.demands", { n: countNodes(tree) })}</span>
          </div>
          <ImpactTree links={links.items} />
        </section>

        <div className="flex flex-col gap-6">
          <Panel title={t("event.proposal")}>
            <ProposalBox item={item} t={t} />
          </Panel>
          <Panel title={t("event.draft")}>
            <DraftSection item={item} drafts={drafts} t={t} mode={mode} asOf={asOf} />
          </Panel>
          <Panel title={t("event.assistant")}>
            <AssistantPanel key={`assistant-${key}-${asOf}-${mode}`} eventKey={key} asOf={asOf} mode={mode} defaultDate={item.arrival.d_original} />
          </Panel>
          <Panel title={t("event.decision")}>
            <DecisionPanel key={`${key}-${asOf}-${mode}`} eventKey={key} asOf={asOf} mode={mode} />
          </Panel>
          <Panel title={t("event.decisionLog")}>
            <DecisionLog entries={decisions.items} t={t} />
          </Panel>
        </div>
      </div>
    </div>
  );
}

