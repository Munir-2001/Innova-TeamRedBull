import { Badge } from "@/components/ui/badge";
import type { ImpactLink } from "@/lib/api/events";
import { buildImpactTree, customerCode, demandSourceLabel, slackText, t2Text, type ImpactNode } from "@/lib/events";
import { formatDate, formatNumber, formatSignedDays } from "@/lib/format";
import { getT } from "@/lib/i18n/server";
import type { T } from "@/lib/i18n/translate";
import { cn } from "@/lib/utils";

import { LinkSourceBadge } from "./event-badges";

function day(iso: string | null): string {
  return iso ? formatDate(iso) : "—";
}

function Fact({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-baseline gap-1 whitespace-nowrap", className)}>
      <span className="text-muted-foreground">{label}</span>
      <span className="tabular-nums">{children}</span>
    </span>
  );
}

function CustomerLine({ link, t }: { link: ImpactLink; t: T }) {
  const code = customerCode(link.ca, link.cn, link.cr);
  const slack = slackText(link.customer_slack, t);
  const t2 = link.customer_slack === null ? null : t2Text(link, t);
  if (!code && !link.customer_link_source) return null;
  return (
    <div data-testid="customer-line" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-muted/50 px-2.5 py-1.5 text-xs">
      <span className="font-medium">{t("tree.customerLine")}</span>
      {code ? <span className="font-mono">{code}</span> : <span className="text-muted-foreground">{t("tree.none")}</span>}
      {link.customer ? (
        <span className="text-muted-foreground">
          {t("tree.customer")} <span className="font-mono text-foreground">{link.customer}</span>
        </span>
      ) : null}
      <LinkSourceBadge source={link.customer_link_source} />
      <Fact label={t("tree.due")}>{day(link.customer_due)}</Fact>
      <span className={cn("font-medium tabular-nums", slack.late ? "text-late" : "text-muted-foreground")}>{slack.text}</span>
      {t2 ? <span className="text-muted-foreground">{t2}</span> : null}
    </div>
  );
}

function Node({ node, t }: { node: ImpactNode; t: T }) {
  const l = node.link;
  return (
    <li className="flex flex-col gap-2">
      <div className={cn("flex flex-col gap-1.5 rounded-lg border px-3 py-2.5", l.hit ? "bg-card" : "bg-muted/30")}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <Badge variant="secondary" className="font-mono">L{l.level}</Badge>
          <span className="font-mono font-medium">{l.prod_code ?? t("tree.bomDemand")}</span>
          {l.prod_item ? <span className="font-mono text-muted-foreground">{l.prod_item}</span> : null}
          <Badge variant="outline" className="font-normal text-muted-foreground">
            {demandSourceLabel(l.demand_source, t)}
          </Badge>
          {l.hit ? null : <span className="text-xs text-muted-foreground">{t("tree.notHit")}</span>}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <Fact label={t("tree.needs")}>
            <span className="font-mono">{l.need_item ?? "—"}</span>
            {l.qty_needed !== null ? ` × ${formatNumber(l.qty_needed, t.locale)}` : ""}
          </Fact>
          <Fact label={t("tree.needDate")}>{day(l.need_date)}</Fact>
          <Fact label={t("tree.cover")}>
            {day(l.cover_base)} → <span className="font-medium">{day(l.cover_new)}</span>
          </Fact>
          <Fact label={t("tree.delay")} className={l.delay_days > 0 ? "text-late" : undefined}>
            {formatSignedDays(l.delay_days, t.locale)}
          </Fact>
          <Fact label={t("tree.plannedEnd")}>{day(l.d_plan_end)}</Fact>
          <Fact label={t("tree.newCompletion")}>{day(l.new_completion)}</Fact>
        </div>
        <CustomerLine link={l} t={t} />
      </div>
      {node.children.length ? (
        <ul className="ml-4 flex flex-col gap-2 border-l pl-4">
          {node.children.map((c) => (
            <Node key={c.id} node={c} t={t} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

/** Level-1 demands of the delayed item, then the higher levels that need their output. */
export async function ImpactTree({ links }: { links: ImpactLink[] }) {
  const t = await getT();
  const roots = buildImpactTree(links);
  if (!roots.length) return <p className="px-5 py-8 text-sm text-muted-foreground">{t("tree.empty")}</p>;
  return (
    <ul aria-label={t("tree.label")} className="flex flex-col gap-2 p-4">
      {roots.map((n) => (
        <Node key={n.id} node={n} t={t} />
      ))}
    </ul>
  );
}
