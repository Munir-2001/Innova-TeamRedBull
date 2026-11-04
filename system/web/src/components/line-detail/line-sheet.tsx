"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { useShell } from "@/components/shell/shell-context";
import { LineDetail } from "@/lib/api/schemas";
import { withAsOf } from "@/lib/asof";
import { useT } from "@/lib/i18n/client";
import { setSearchParam } from "@/lib/url-state";

import { DetailSheet } from "./detail-sheet";
import { LineDetailView } from "./line-detail-view";

const LINE_KEY = /^[\w.-]{1,40}$/;

type Load = { key: string; asOf: string } & (
  | { status: "ready"; line: LineDetail }
  | { status: "missing" }
  | { status: "error" }
);

/** Detail sheet driven by ?line=. Fetches only that line; the list stays as it is. */
export function LineSheet() {
  const t = useT();
  const { asOf, today } = useShell();
  const raw = useSearchParams().get("line");
  const key = raw && LINE_KEY.test(raw) ? raw : null;
  const [load, setLoad] = useState<Load | null>(null);

  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    fetch(`/api/lines/${key}?as_of=${asOf}`, { signal: controller.signal })
      .then(async (r) => {
        if (r.status === 404) return setLoad({ key, asOf, status: "missing" });
        if (!r.ok) throw new Error(String(r.status));
        setLoad({ key, asOf, status: "ready", line: LineDetail.parse(await r.json()) });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setLoad({ key, asOf, status: "error" });
        return error;
      });
    return () => controller.abort();
  }, [key, asOf]);

  if (!key) return null;
  const current = load && load.key === key && load.asOf === asOf ? load : null;
  const title = current?.status === "ready" ? current.line.display : key;
  return (
    <DetailSheet title={title} fullHref={withAsOf(`/orders/${key}`, asOf, today)} onClose={() => setSearchParam("line", null)}>
      {!current ? (
        <div className="flex flex-col gap-4" aria-busy="true" aria-label={t("line.loading")}>
          <Skeleton className="h-7 w-56" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : current.status === "ready" ? (
        <LineDetailView line={current.line} asOf={asOf} />
      ) : (
        <p className="text-sm text-muted-foreground">
          {current.status === "missing" ? t("line.missing") : t("line.loadError")}
        </p>
      )}
    </DetailSheet>
  );
}
