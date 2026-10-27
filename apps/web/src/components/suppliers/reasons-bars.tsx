const LABELS: Record<string, string> = {
  material_shortage: "Material shortage",
  production_capacity: "Production capacity",
  logistics_transport: "Transport",
  customs: "Customs",
  weather_force_majeure: "Weather / force majeure",
  strike: "Strike",
  quality_rework: "Quality / rework",
  holidays_closure: "Holidays / closure",
  customer_request: "Customer request",
  admin_payment: "Admin / payment",
  documentation_missing: "Missing documents",
  minimum_quantity: "Minimum quantity",
  none_stated: "No reason given",
  other: "Other",
};

/** Horizontal bars with direct labels (no legend), one neutral colour. */
export function ReasonsBars({ reasons }: { reasons: { category: string; count: number }[] }) {
  const total = reasons.reduce((s, r) => s + r.count, 0);
  if (!total) return <p className="text-sm text-muted-foreground">No delay reasons reported.</p>;
  const max = Math.max(...reasons.map((r) => r.count));
  return (
    <ul className="flex flex-col gap-2" aria-label="Delay reasons">
      {reasons.map((r) => (
        <li key={r.category} className="grid grid-cols-[10rem_minmax(0,1fr)_3rem] items-center gap-3 text-sm">
          <span className="truncate">{LABELS[r.category] ?? r.category}</span>
          <span className="h-2 overflow-hidden rounded-full bg-muted">
            <span className="block h-full rounded-full bg-wait" style={{ width: `${(r.count / max) * 100}%` }} />
          </span>
          <span className="text-right font-mono text-muted-foreground tabular-nums">{r.count}</span>
        </li>
      ))}
    </ul>
  );
}
