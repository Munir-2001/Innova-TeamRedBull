"use client";

import { CheckIcon, CopyIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n/client";

/** Our draft to the supplier: shown and copied, never sent by the tool. */
export function DraftBox({ subject, body }: { subject: string; body: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(`${subject}\n\n${body}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error(t("draft.copyFailed"));
    }
  }

  return (
    <div className="flex flex-col gap-3 p-5">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs font-medium text-muted-foreground">{t("draft.only")}</span>
        <Button size="sm" variant="outline" onClick={copy}>
          {copied ? <CheckIcon data-icon="inline-start" /> : <CopyIcon data-icon="inline-start" />}
          {copied ? t("common.copied") : t("common.copy")}
        </Button>
      </div>
      <p className="text-sm font-medium">{subject}</p>
      <pre className="font-sans text-sm whitespace-pre-wrap text-muted-foreground">{body}</pre>
    </div>
  );
}
