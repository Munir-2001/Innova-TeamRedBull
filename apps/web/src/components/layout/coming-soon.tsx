"use client";

import { useT } from "@/lib/i18n/client";

export function ComingSoon({ title, phase, children }: {
  title: string;
  phase: number;
  children: React.ReactNode;
}) {
  const t = useT();
  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      <div className="rounded-xl border border-dashed px-6 py-10 text-sm text-muted-foreground">
        <p>{children}</p>
        <p className="mt-2">{t("settings.comingSoon", { phase })}</p>
      </div>
    </section>
  );
}
