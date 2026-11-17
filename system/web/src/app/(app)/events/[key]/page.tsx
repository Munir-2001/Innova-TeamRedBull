import { ArrowLeftIcon, MailIcon, TriangleAlertIcon } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { Panel } from "@/components/data/panel";
import { AssistantPanel } from "@/components/events/assistant-panel";
import { LinkByHandBadge, SourceBadge, UrgencyBadge } from "@/components/events/event-badges";
import { buttonVariants } from "@/components/ui/button";
import { DecisionPanel } from "@/components/events/decision-panel";
import { DraftBox } from "@/components/events/draft-box";
import { ImpactTree } from "@/components/events/impact-tree";
import { FilterChips, type ChipDef } from "@/components/table/filter-chips";
import { api, NotFoundError } from "@/lib/api/client";
import { DRAFT_LANGUAGES, type ArrivalMode, type DecisionEntry, type EmailText, type EventDetail, type SupplierDraft } from "@/lib/api/events";
import { defaultDraftLanguage } from "@/lib/drafts";
import type { Locale } from "@/lib/i18n/config";
import { withAsOf } from "@/lib/asof";
import { formatDate, formatEuro, formatFixed, formatNumber, formatPercent, formatSignedDays, formatTime } from "@/lib/format";
import { isDemoParam, withDemo } from "@/lib/demo";
import {
  anyPlannerActionLabel,
  anyProposalLabel,
  buildImpactTree,
  confidenceLabel,
  countNodes,
  isEventKey,
  localized,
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

/** One inline fact of the PO line: label, then value (the title already names the PO and item). */
function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="tabular-nums">{children}</dd>
    </div>
  );
}

/** The PO line in one or two rows of facts: quantity, dates, delay, link confidence, risk. */
function Facts({ item, t }: { item: EventDetail; t: T }) {
  const { event, arrival, predicted } = item;
  const estimate = item.source === "predicted" || arrival.estimated;
  return (
    <dl aria-label={t("event.facts")} className="flex flex-wrap items-baseline gap-x-6 gap-y-1.5 text-sm">
      <Fact label={t("event.supplierAccount")}>
        <span className="font-mono">{event.po_supplier}</span>
      </Fact>
      <Fact label={t("event.quantity")}>{orDash(qty(event.qty_used ?? event.po_qty, t))}</Fact>
      <Fact label={t("event.originalDate")}>{arrival.d_original ? formatDate(arrival.d_original) : "—"}</Fact>
      <Fact label={t(item.source === "predicted" ? "event.predictedArrival" : estimate ? "event.expectedArrival" : "event.announcedArrival")}>
        {arrival.arrivals.length
          ? arrival.arrivals.map((p, i) => (
              <span key={`${p.on}-${i}`}>
                {i > 0 ? " + " : ""}
                {formatDate(p.on)}
                {arrival.arrivals.length > 1 ? <span className="text-muted-foreground"> ({t("event.part", { i: i + 1, qty: formatNumber(p.qty, t.locale) })})</span> : null}
              </span>
            ))
          : "—"}
        {estimate ? (
          <span className="text-muted-foreground">
            {" "}
            · {t("common.ourEstimate")}
            {arrival.shift_days ? ` ${t("event.shiftAdded", { n: formatNumber(arrival.shift_days, t.locale) })}` : ""}
          </span>
        ) : null}
      </Fact>
      <Fact label={t("event.delay")}>
        <span className={cn(arrival.delay_days && arrival.delay_days > 0 ? "font-medium text-late" : undefined)}>
          {arrival.delay_days === null ? "—" : formatSignedDays(arrival.delay_days, t.locale)}
        </span>
      </Fact>
      <Fact label={t("event.linkConfidence")}>{confidenceLabel(item.link_confidence, t)}</Fact>
      {predicted ? (
        <>
          <Fact label={t("event.pLate")}>{formatPercent(predicted.p_late, t.locale)}</Fact>
          <Fact label={t("event.expectedSlip")}>{predicted.expected_slip_days === null ? "—" : formatSignedDays(predicted.expected_slip_days, t.locale)}</Fact>
          <Fact label={t("event.scoredOn")}>{formatDate(predicted.as_of)} · {t("event.rank", { n: predicted.rank })}</Fact>
          <Fact label={t("event.topReasons")}>{item.text.top_reasons?.length ? item.text.top_reasons.map((r) => localized(r, t)).join(", ") : "—"}</Fact>
        </>
      ) : null}
    </dl>
  );
}

/** The decision at the top: urgency, action, why, the key numbers, then Accept / Edit / Reject. */
function ProposalCard({
  item,
  t,
  hasDraft,
  decision,
}: {
  item: EventDetail;
  t: T;
  hasDraft: boolean;
  decision: React.ReactNode;
}) {
  const p = item.proposal;
  const s = item.impact.summary;
  return (
    <section
      aria-labelledby="proposal-heading"
      className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs lg:max-h-[calc(100dvh-7.5rem)] lg:overflow-y-auto"
    >
      <div className="flex flex-col gap-3 border-b p-5">
        <div className="flex items-center justify-between gap-2">
          <h2 id="proposal-heading" className="field-label">
            {t("event.proposal")}
          </h2>
          <UrgencyBadge urgency={p.urgency} />
        </div>
        <p className="text-xl font-semibold tracking-tight first-letter:uppercase">{proposalLabel(p.action, t)}</p>
        {item.text.reason_line ? (
          <p data-testid="reason-line" className="text-sm font-medium">
            {localized(item.text.reason_line, t)}
          </p>
        ) : null}
        <p className="text-sm">{localized(item.text.reason, t)}</p>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
          <Field label={t("event.customerLinesLate")}>
            <span className={cn(s.customer_lines_hit > 0 && "font-medium text-late")}>{s.customer_lines_hit}</span>
          </Field>
          <Field label={t("event.worstMargin")}>
            <span className={cn(s.worst_slack !== null && s.worst_slack < 0 && "font-medium text-late")}>{marginText(s.worst_slack, t)}</span>
          </Field>
          <Field label={t("event.prodOrdersHit")}>{s.prod_orders_hit}</Field>
          <Field label={t("event.shortQty")}>{formatNumber(s.short_qty, t.locale)}</Field>
          <Field label={t("event.valueExposed")}>
            <span data-testid="value-exposed">{s.value_customers_late === null ? "—" : formatEuro(s.value_customers_late, t.locale)}</span>
          </Field>
          {p.partial_qty !== null && p.action === "ask_partial" ? (
            <Field label={t("event.askPartial")}>
              {t("event.partialQty", { qty: formatNumber(p.partial_qty, t.locale) })}
              {p.partial_by ? t("event.partialBy", { date: formatDate(p.partial_by) }) : ""}
            </Field>
          ) : null}
          <Field label={t("event.priority")}>{formatFixed(p.priority, t.locale, 2)}</Field>
        </dl>
        {p.trace.length ? (
          <div className="flex flex-col gap-1">
            <span className="field-label">{t("event.why")}</span>
            <ul className="flex list-disc flex-col gap-0.5 pl-5 text-xs text-muted-foreground">
              {item.text.trace.map((line, i) => (
                <li key={i}>{localized(line, t)}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {hasDraft ? (
          <a href="#draft" className={cn(buttonVariants({ variant: "outline" }), "w-fit pointer-coarse:h-9")}>
            <MailIcon data-icon="inline-start" /> {t("event.toDraft")}
          </a>
        ) : null}
      </div>
      <div>
        <h3 className="sr-only">{t("event.decision")}</h3>
        {decision}
      </div>
    </section>
  );
}

/** The supplier's track record as of the email date (supplier_history): late share, slip, lines. */
function SupplierCard({ item, t }: { item: EventDetail; t: T }) {
  const s = item.supplier;
  if (!s) return null;
  const note =
    s.n_lines === 0
      ? t("supplier.noHistory", { date: formatDate(s.as_of) })
      : t("supplier.basis", { date: formatDate(s.as_of), n: formatNumber(s.n_reslip_events, t.locale) });
  return (
    <div className="flex flex-col gap-3 px-5 py-4">
      <dl data-testid="supplier-card" className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
        <Field label={t("supplier.lateShare")}>
          {s.late_share === null ? "—" : formatPercent(s.late_share, t.locale)}
        </Field>
        <Field label={t("supplier.meanDaysLate")}>{s.mean_days_late === null ? "—" : formatSignedDays(s.mean_days_late, t.locale)}</Field>
        <Field label={t("supplier.p80Slip")}>{s.p80_reslip_days === null ? "—" : formatSignedDays(s.p80_reslip_days, t.locale)}</Field>
        <Field label={t("supplier.lines")}>{formatNumber(s.n_lines, t.locale)}</Field>
      </dl>
      <p className="text-xs text-muted-foreground">{note}</p>
    </div>
  );
}

/** The supplier's email, collapsed (SHOW_EMAIL_TEXT on and a body exported); read-only text. */
function EmailTextCard({ email, t }: { email: EmailText; t: T }) {
  return (
    <details data-testid="email-text" className="group rounded-xl border bg-card shadow-xs">
      <summary className="flex h-12 cursor-pointer list-none items-center justify-between gap-2 px-5 text-sm font-semibold [&::-webkit-details-marker]:hidden">
        <span>{t("email.title")}</span>
        <span className="text-xs font-normal text-muted-foreground group-open:hidden">{t("email.show")}</span>
      </summary>
      <div className="flex flex-col gap-2 border-t px-5 py-4">
        <pre className="font-sans text-sm whitespace-pre-wrap">{email.body}</pre>
        <p className="text-xs text-muted-foreground">{t("email.note")}</p>
      </div>
    </details>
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
  // the same supplier on every language's draft (reference data)
  const supplierLanguage = Object.values(drafts).find((d) => d?.supplier_language)?.supplier_language ?? null;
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
      defaultLanguage={defaultDraftLanguage(t.locale, supplierLanguage)}
      supplierLanguage={supplierLanguage}
      routeKey={item.key}
      eventKey={item.event_key}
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
  const [item, links, decisions, meta] = await Promise.all([
    api.event(asOf, key, mode).catch(notFoundOn404),
    api.eventLinks(asOf, key, mode).catch(notFoundOn404),
    api.eventDecisions(asOf, key).catch(notFoundOn404),
    api.eventsMeta().catch(() => null),
  ]);
  // the email's text only when the agent says it is on (SHOW_EMAIL_TEXT) and it exists
  const email =
    meta?.show_email_text && item.source === "announced"
      ? await api.eventEmailText(asOf, key).catch((error: unknown) => {
          if (error instanceof NotFoundError) return null;
          throw error;
        })
      : null;
  // both languages up front: the switch in the draft box is instant (drafts only, never sent)
  const wantsDraft = !item.link_by_hand && item.proposal.action !== "accept";
  const draftList = wantsDraft
    ? await Promise.all(DRAFT_LANGUAGES.map((lang) => api.eventDraft(asOf, key, mode, lang).catch(notFoundOn404)))
    : [];
  const drafts: Partial<Record<Locale, SupplierDraft>> = Object.fromEntries(draftList.map((d) => [d.language, d]));
  const tree = buildImpactTree(links.items);
  const back = withDemo(withAsOf(mode === "announced" ? "/" : `/?mode=${mode}`, asOf, today), isDemoParam(raw));

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-5">
      <Link href={back} className="inline-flex w-fit items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeftIcon className="size-3.5" /> {t("event.back")}
      </Link>

      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <SourceBadge card={{ source: item.source, p_late: item.predicted?.p_late ?? null }} />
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
        <Facts item={item} t={t} />
      </div>

      {/* DOM order = mobile order: the decision first, then the impact; side by side from lg */}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] xl:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
        <aside className="flex flex-col gap-6 lg:sticky lg:top-24 lg:col-start-2 lg:row-start-1 lg:self-start">
          <ProposalCard
            item={item}
            t={t}
            hasDraft={wantsDraft}
            decision={<DecisionPanel key={`${key}-${asOf}-${mode}`} routeKey={key} eventKey={item.event_key} asOf={asOf} mode={mode} />}
          />
        </aside>

        <div className="flex min-w-0 flex-col gap-6 lg:col-start-1 lg:row-start-1">
          <section className="flex flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
            <div className="flex h-12 items-center justify-between border-b px-5">
              <h2 className="text-sm font-semibold">{t("event.impact")}</h2>
              <span className="text-xs text-muted-foreground">{t.n("event.demands", countNodes(tree))}</span>
            </div>
            <ImpactTree links={links.items} />
          </section>
          <Panel title={t("supplier.card")}>
            <SupplierCard item={item} t={t} />
          </Panel>
          {email ? <EmailTextCard email={email} t={t} /> : null}
          <Panel title={t("event.draft")} id="draft">
            <DraftSection item={item} drafts={drafts} t={t} mode={mode} asOf={asOf} />
          </Panel>
          <Panel title={t("event.assistant")}>
            <AssistantPanel key={`assistant-${key}-${asOf}-${mode}`} eventKey={key} asOf={asOf} mode={mode} defaultDate={item.arrival.d_original} />
          </Panel>
          <Panel title={t("event.decisionLog")}>
            <DecisionLog entries={decisions.items} t={t} />
            {decisions.stale_items?.length ? (
              <p className="border-t px-5 py-2.5 text-sm text-muted-foreground">{t("event.staleDecisions", { count: decisions.stale_items.length })}</p>
            ) : null}
          </Panel>
        </div>
      </div>
    </div>
  );
}
