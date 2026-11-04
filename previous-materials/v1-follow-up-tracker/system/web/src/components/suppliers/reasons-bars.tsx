"use client";

import { formatNumber } from "@/lib/format";
import { useT } from "@/lib/i18n/client";
import { hasMessage, type T } from "@/lib/i18n/translate";

function reasonLabel(category: string, t: T): string {
  const key = `suppliers.reason.${category}`;
  return hasMessage(key) ? t(key) : category;
}

/** Horizontal bars with direct labels (no legend), one neutral colour. */
export function ReasonsBars({ reasons }: { reasons: { category: string; count: number }[] }) {
  const t = useT();
  const total = reasons.reduce((s, r) => s + r.count, 0);
  if (!total) return <p className="text-sm text-muted-foreground">{t("suppliers.reasons.none")}</p>;
  const max = Math.max(...reasons.map((r) => r.count));
  return (
    <ul className="flex flex-col gap-2" aria-label={t("suppliers.reasons.label")}>
      {reasons.map((r) => (
        <li key={r.category} className="grid grid-cols-[10rem_minmax(0,1fr)_3rem] items-center gap-3 text-sm">
          <span className="truncate">{reasonLabel(r.category, t)}</span>
          <span className="h-2 overflow-hidden rounded-full bg-muted">
            <span className="block h-full rounded-full bg-wait" style={{ width: `${(r.count / max) * 100}%` }} />
          </span>
          <span className="text-right font-mono text-muted-foreground tabular-nums">{formatNumber(r.count, t.locale)}</span>
        </li>
      ))}
    </ul>
  );
}
