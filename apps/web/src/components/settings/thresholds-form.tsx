"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { SettingsOverview } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";

type Thresholds = SettingsOverview["thresholds"];

type Unit = "wd" | "days" | null;

const FIELDS: { key: keyof Thresholds; unit: Unit; trigger?: string; min: number; max: number }[] = [
  { key: "no_confirmation_wd", unit: "wd", trigger: "no_confirmation", min: 1, max: 20 },
  { key: "no_reply_wd", unit: "wd", trigger: "no_reply", min: 1, max: 20 },
  { key: "need_date_near_wd", unit: "wd", trigger: "need_date_near", min: 1, max: 30 },
  { key: "overdue_no_news_days", unit: "days", trigger: "overdue_no_news", min: 1, max: 60 },
  { key: "high_risk_score", unit: null, trigger: "high_risk_confirmed", min: 1, max: 100 },
  { key: "max_per_supplier_week", unit: null, min: 1, max: 20 },
];

export function ThresholdsForm({ thresholds, preview }: { thresholds: Thresholds; preview: Record<string, number> }) {
  const t = useT();
  const [values, setValues] = useState(thresholds);
  const dirty = FIELDS.some((f) => values[f.key] !== thresholds[f.key]);
  const total = Object.values(preview).reduce((a, b) => a + b, 0);
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        toast(t("settings.readOnly"), { description: t("settings.readOnlyHint") });
      }}
    >
      <p className="text-sm text-muted-foreground">
        {t("settings.previewBefore")} <span className="font-medium text-foreground tabular-nums">{total}</span> {t("settings.previewAfter")}
      </p>
      <div className="flex flex-col divide-y rounded-xl border">
        {FIELDS.map((f) => (
          <label key={f.key} className="grid grid-cols-[minmax(0,1fr)_6rem_3rem_7rem] items-center gap-3 px-4 py-2.5 text-sm">
            <span>{t(`settings.field.${f.key}`)}</span>
            <Input
              type="number"
              min={f.min}
              max={f.max}
              value={values[f.key]}
              onChange={(e) => setValues({ ...values, [f.key]: Number(e.target.value) })}
              className="h-8 text-right font-mono"
            />
            <span className="text-muted-foreground">{f.unit ? t(`settings.unit.${f.unit}`) : ""}</span>
            <span className="text-right text-muted-foreground tabular-nums">
              {f.trigger ? t("settings.lastWeek", { n: preview[f.trigger] ?? 0 }) : ""}
            </span>
          </label>
        ))}
      </div>
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={!dirty}>
          {t("settings.save")}
        </Button>
        {dirty ? (
          <Button type="button" variant="ghost" onClick={() => setValues(thresholds)}>
            {t("settings.reset")}
          </Button>
        ) : null}
      </div>
    </form>
  );
}
