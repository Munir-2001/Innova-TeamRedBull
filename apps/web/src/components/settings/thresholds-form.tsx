"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { SettingsOverview } from "@/lib/api/schemas";

type Thresholds = SettingsOverview["thresholds"];

const FIELDS: { key: keyof Thresholds; label: string; unit: string; trigger?: string; min: number; max: number }[] = [
  { key: "no_confirmation_wd", label: "No confirmation after", unit: "wd", trigger: "no_confirmation", min: 1, max: 20 },
  { key: "no_reply_wd", label: "No reply after", unit: "wd", trigger: "no_reply", min: 1, max: 20 },
  { key: "need_date_near_wd", label: "Need date within", unit: "wd", trigger: "need_date_near", min: 1, max: 30 },
  { key: "overdue_no_news_days", label: "Overdue with no email for", unit: "days", trigger: "overdue_no_news", min: 1, max: 60 },
  { key: "high_risk_score", label: "High risk score ≥", unit: "", trigger: "high_risk_confirmed", min: 1, max: 100 },
  { key: "max_per_supplier_week", label: "Max follow-ups per supplier per week", unit: "", min: 1, max: 20 },
];

export function ThresholdsForm({ thresholds, preview }: { thresholds: Thresholds; preview: Record<string, number> }) {
  const [values, setValues] = useState(thresholds);
  const dirty = FIELDS.some((f) => values[f.key] !== thresholds[f.key]);
  const total = Object.values(preview).reduce((a, b) => a + b, 0);
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        toast("Thresholds are read-only in this preview", { description: "Editing and the live recount arrive with the trigger engine (Phase 2)." });
      }}
    >
      <p className="text-sm text-muted-foreground">
        With these thresholds, <span className="font-medium text-foreground tabular-nums">{total}</span> follow-ups would have
        triggered in the week before the selected date.
      </p>
      <div className="flex flex-col divide-y rounded-xl border">
        {FIELDS.map((f) => (
          <label key={f.key} className="grid grid-cols-[minmax(0,1fr)_6rem_3rem_7rem] items-center gap-3 px-4 py-2.5 text-sm">
            <span>{f.label}</span>
            <Input
              type="number"
              min={f.min}
              max={f.max}
              value={values[f.key]}
              onChange={(e) => setValues({ ...values, [f.key]: Number(e.target.value) })}
              className="h-8 text-right font-mono"
            />
            <span className="text-muted-foreground">{f.unit}</span>
            <span className="text-right text-muted-foreground tabular-nums">
              {f.trigger ? `${preview[f.trigger] ?? 0} last week` : ""}
            </span>
          </label>
        ))}
      </div>
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={!dirty}>
          Save thresholds
        </Button>
        {dirty ? (
          <Button type="button" variant="ghost" onClick={() => setValues(thresholds)}>
            Reset
          </Button>
        ) : null}
      </div>
    </form>
  );
}
