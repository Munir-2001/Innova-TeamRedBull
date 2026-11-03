"use client";

import { RelDate } from "@/components/data/rel-date";
import { RiskBar } from "@/components/data/risk-bar";
import { StatePill } from "@/components/data/state";
import { GapBadge } from "@/components/data/gap-badge";
import type { LineDetail } from "@/lib/api/schemas";
import { formatDate, formatNumber } from "@/lib/format";
import { useT } from "@/lib/i18n/client";

import { LineActions } from "./line-actions";
import { CarbonStack } from "./carbon-stack";
import { PromiseChart } from "./promise-chart";
import { TimelineFeed } from "./timeline-feed";

function Section({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-sm font-semibold">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="field-label">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function LineDetailView({ line, asOf, headingLevel = "h2" }: { line: LineDetail; asOf: string; headingLevel?: "h1" | "h2" }) {
  const t = useT();
  const Heading = headingLevel;
  const supplierLabel = line.supplier.name ?? line.supplier.account;
  const { prod_orders, customer_lines } = line.downstream_detail;
  return (
    <article className="flex flex-col gap-7">
      <header className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <Heading className="font-mono text-xl font-medium">{line.display}</Heading>
          <StatePill state={line.state} />
          <span className="text-sm text-muted-foreground">{line.order_code}</span>
        </div>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
          <Fact label={t("line.supplier")}>
            <span className="block truncate">{supplierLabel}</span>
            <span className="font-mono text-xs text-muted-foreground">
              {line.supplier.account} · {t("line.group", { group: line.supplier.group })}
            </span>
          </Fact>
          <Fact label={t("line.item")}>
            <span className="font-mono">{line.item.code}</span>
            {line.item.description ? <span className="block truncate text-xs text-muted-foreground">{line.item.description}</span> : null}
          </Fact>
          <Fact label={t("line.quantity")}>
            <span className="font-mono tabular-nums">{formatNumber(line.qty, t.locale)}</span>
          </Fact>
          <Fact label={t("line.ordered")}>{formatDate(line.d_order)}</Fact>
          <Fact label={t("line.need")}>
            <RelDate date={line.need_date} asOf={asOf} emphasis />
          </Fact>
          <Fact label={t("line.promise")}>
            <RelDate date={line.promise.date} asOf={asOf} previous={line.promise.previous} />
          </Fact>
          <Fact label={t("line.gap")}>
            <GapBadge gapWd={line.gap_wd} />
          </Fact>
          <Fact label={t("line.received")}>{line.received_on ? formatDate(line.received_on) : "—"}</Fact>
        </dl>
        <LineActions lineKey={line.key} display={line.display} supplierLabel={supplierLabel} />
      </header>

      <Section title={t("line.risk")}>
        <div className="flex flex-col gap-3 rounded-xl border p-4 sm:flex-row sm:items-start sm:gap-8">
          <RiskBar score={line.risk.score} className="w-28 shrink-0" />
          {line.risk.reasons.length ? (
            <ul className="flex flex-col gap-1.5 text-sm">
              {line.risk.reasons.map((r) => (
                <li key={r.code} className="flex gap-2">
                  <span aria-hidden className="mt-2 size-1 shrink-0 rounded-full bg-muted-foreground" />
                  {r.text}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">{t("line.noRisk")}</p>
          )}
        </div>
      </Section>

      <Section title={t("line.promiseHistory")}>
        <div className="grid gap-4 rounded-xl border p-4 lg:grid-cols-[minmax(0,1fr)_17rem] lg:items-start">
          <PromiseChart
            orderDate={line.d_order}
            needDate={line.need_date}
            asOf={asOf}
            receivedOn={line.received_on}
            promises={line.promises}
          />
          <CarbonStack promises={line.promises} asOf={asOf} />
        </div>
      </Section>

      <Section title={t("line.timeline")} aside={<span className="text-xs text-muted-foreground">{t("line.timelineHint")}</span>}>
        {line.timeline.length ? (
          <TimelineFeed entries={line.timeline} asOf={asOf} />
        ) : (
          <p className="text-sm text-muted-foreground">{t("line.noEvents")}</p>
        )}
      </Section>

      <Section title={t("line.downstream")}>
        {prod_orders.length || customer_lines.length ? (
          <div className="grid gap-4 lg:grid-cols-2">
            <table className="w-full text-sm">
              <caption className="pb-2 text-left text-xs text-muted-foreground">{t("line.prodOrders")}</caption>
              <tbody>
                {prod_orders.map((p) => (
                  <tr key={p.prod_order} className="border-b last:border-b-0">
                    <td className="py-2 font-mono">{p.prod_order}</td>
                    <td className="py-2 font-mono text-muted-foreground">{p.product}</td>
                    <td className="py-2 text-right whitespace-nowrap">
                      <RelDate date={p.d_needed} asOf={asOf} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <table className="w-full text-sm">
              <caption className="pb-2 text-left text-xs text-muted-foreground">{t("line.customerLines")}</caption>
              <tbody>
                {customer_lines.map((c) => (
                  <tr key={c.customer_line} className="border-b last:border-b-0">
                    <td className="py-2 font-mono">{c.customer_line}</td>
                    <td className="py-2 text-muted-foreground">{c.customer}</td>
                    <td className="py-2 text-right whitespace-nowrap">
                      <RelDate date={c.d_confirmed ?? c.d_requested} asOf={asOf} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">{t("line.noDownstream")}</p>
        )}
      </Section>

      <Section title={t("line.followups")}>
        {line.followups.length ? (
          <ul className="text-sm">
            {line.followups.map((f) => (
              <li key={f.id}>
                {f.trigger_label} · {formatDate(f.created_on)}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">{t("line.noFollowups")}</p>
        )}
      </Section>
    </article>
  );
}
