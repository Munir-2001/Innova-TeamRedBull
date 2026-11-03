"use client";

import { TriangleAlertIcon } from "lucide-react";

import { EmptyState } from "@/components/data/empty-state";
import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n/client";

export default function AppError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const t = useT();
  return (
    <div className="rounded-xl border bg-card shadow-xs">
      <EmptyState
        icon={<TriangleAlertIcon className="size-4" strokeWidth={1.5} />}
        title={t("error.title")}
        description={t("error.description")}
      />
      <div className="flex justify-center pb-10">
        <Button variant="outline" onClick={reset}>
          {t("common.tryAgain")}
        </Button>
      </div>
    </div>
  );
}
