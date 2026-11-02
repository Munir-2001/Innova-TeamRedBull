import { Badge } from "@/components/ui/badge";
import type { ImpactLink } from "@/lib/api/events";
import { formatDay } from "@/lib/dates";
import { buildImpactTree, customerCode, formatDays, slackText, type ImpactNode } from "@/lib/events";
import { cn } from "@/lib/utils";

import { LinkSourceBadge } from "./event-badges";

function day(iso: string | null, ref: string): string {
  return iso ? formatDay(iso, ref) : "—";
}

function Fact({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-baseline gap-1 whitespace-nowrap", className)}>
      <span className="text-muted-foreground">{label}</span>
      <span className="tabular-nums">{children}</span>
    </span>
  );
}

function CustomerLine({ link, asOf }: { link: ImpactLink; asOf: string }) {
  const code = customerCode(link.ca, link.cn, link.cr);
  const slack = slackText(link.customer_slack);
  if (!code && !link.customer_link_source) return null;
  return (
    <div data-testid="customer-line" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-muted/50 px-2.5 py-1.5 text-xs">
      <span className="font-medium">Customer line</span>
      {code ? <span className="font-mono">{code}</span> : <span className="text-muted-foreground">none</span>}
      {link.customer ? (
        <span className="text-muted-foreground">
          customer <span className="font-mono text-foreground">{link.customer}</span>
        </span>
      ) : null}
      <LinkSourceBadge source={link.customer_link_source} />
      <Fact label="due">{day(link.customer_due, asOf)}</Fact>
      <span className={cn("font-medium tabular-nums", slack.late ? "text-late" : "text-muted-foreground")}>{slack.text}</span>
    </div>
  );
}

function Node({ node, asOf }: { node: ImpactNode; asOf: string }) {
  const l = node.link;
  return (
    <li className="flex flex-col gap-2">
      <div className={cn("flex flex-col gap-1.5 rounded-lg border px-3 py-2.5", l.hit ? "bg-card" : "bg-muted/30")}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
          <Badge variant="secondary" className="font-mono">L{l.level}</Badge>
          <span className="font-mono font-medium">{l.prod_code ?? "BOM demand"}</span>
          {l.prod_item ? <span className="font-mono text-muted-foreground">{l.prod_item}</span> : null}
          <Badge variant="outline" className="font-normal text-muted-foreground">
            {l.demand_source === "as_built" ? "as-built" : "BOM"}
          </Badge>
          {l.hit ? null : <span className="text-xs text-muted-foreground">not hit</span>}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <Fact label="needs">
            <span className="font-mono">{l.need_item ?? "—"}</span>
            {l.qty_needed !== null ? ` × ${l.qty_needed}` : ""}
          </Fact>
          <Fact label="need date">{day(l.need_date, asOf)}</Fact>
          <Fact label="cover">
            {day(l.cover_base, asOf)} → <span className="font-medium">{day(l.cover_new, asOf)}</span>
          </Fact>
          <Fact label="delay" className={l.delay_days > 0 ? "text-late" : undefined}>
            {formatDays(l.delay_days)}
          </Fact>
          <Fact label="planned end">{day(l.d_plan_end, asOf)}</Fact>
          <Fact label="new completion">{day(l.new_completion, asOf)}</Fact>
        </div>
        <CustomerLine link={l} asOf={asOf} />
      </div>
      {node.children.length ? (
        <ul className="ml-4 flex flex-col gap-2 border-l pl-4">
          {node.children.map((c) => (
            <Node key={c.id} node={c} asOf={asOf} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

/** Level-1 demands of the delayed item, then the higher levels that need their output. */
export function ImpactTree({ links, asOf }: { links: ImpactLink[]; asOf: string }) {
  const roots = buildImpactTree(links);
  if (!roots.length) return <p className="px-5 py-8 text-sm text-muted-foreground">No demand needs this item: nothing is hit.</p>;
  return (
    <ul aria-label="Impact tree" className="flex flex-col gap-2 p-4">
      {roots.map((n) => (
        <Node key={n.id} node={n} asOf={asOf} />
      ))}
    </ul>
  );
}
