"use client";

import { CheckIcon, CopyIcon, MailIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { buttonVariants, Button } from "@/components/ui/button";
import type { SupplierDraft } from "@/lib/api/events";
import { draftText, mailtoHref, supplierLanguageCode, type DraftUse } from "@/lib/drafts";
import { LOCALES, type Locale } from "@/lib/i18n/config";
import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

import { logDraftUse } from "@/app/(app)/events/actions";

type Drafts = Partial<Record<Locale, SupplierDraft>>;

/**
 * Our draft to the supplier, in Italian or English: shown, copied or opened in the planner's mail
 * app (no recipient: the contract has no supplier address). Never sent by the tool.
 */
export function DraftBox({
  drafts,
  defaultLanguage,
  supplierLanguage,
  routeKey,
  eventKey,
  asOf,
  mode,
}: {
  drafts: Drafts;
  defaultLanguage: Locale;
  /** the supplier's language from the data (ISO 639-1); null = unknown */
  supplierLanguage?: string | null;
  routeKey: string;
  /** the item's stable `event_key` (see DecisionPanel) */
  eventKey: string;
  asOf: string;
  mode: string;
}) {
  const t = useT();
  const available = LOCALES.filter((l) => drafts[l]?.drafted);
  const [language, setLanguage] = useState<Locale>(available.includes(defaultLanguage) ? defaultLanguage : (available[0] ?? defaultLanguage));
  const [copied, setCopied] = useState(false);
  const draft = drafts[language];

  if (!draft?.drafted) {
    return <p className="p-5 text-sm text-muted-foreground">{draft?.refused_reason ?? t("event.noDraft")}</p>;
  }

  function log(kind: DraftUse) {
    void logDraftUse({ key: routeKey, eventKey, asOf, mode, kind, language }).then((result) => {
      if (!result.ok) toast.warning(t("draft.notLogged"));
    });
  }

  async function copy(subject: string, body: string) {
    try {
      await navigator.clipboard.writeText(draftText(subject, body));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
      log("draft_copied");
    } catch {
      toast.error(t("draft.copyFailed"));
    }
  }

  return (
    <div className="flex flex-col gap-3 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
          <span className="font-medium">{t("draft.only")}</span>
          <span data-testid="supplier-language">
            {t("draft.supplierLanguage", { code: supplierLanguageCode(supplierLanguage) ?? t("draft.supplierLanguageUnknown") })}
          </span>
        </span>
        <div role="radiogroup" aria-label={t("draft.language")} className="inline-flex h-8 items-stretch gap-0.5 rounded-lg bg-muted p-0.5 pointer-coarse:h-10">
          {LOCALES.map((value) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={language === value}
              aria-label={t(`lang.${value}`)}
              disabled={!drafts[value]?.drafted}
              onClick={() => setLanguage(value)}
              className={cn(
                "min-w-8 rounded-md px-2 text-xs font-medium uppercase pointer-coarse:min-w-9 text-muted-foreground transition-all hover:text-foreground disabled:opacity-50",
                language === value && "bg-background text-foreground shadow-xs",
              )}
            >
              {value}
            </button>
          ))}
        </div>
      </div>
      <p className="text-sm font-medium" data-testid="draft-subject">
        {draft.subject}
      </p>
      <pre className="font-sans text-sm whitespace-pre-wrap text-muted-foreground" data-testid="draft-body">
        {draft.body}
      </pre>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" className="pointer-coarse:h-9" onClick={() => copy(draft.subject, draft.body)}>
          {copied ? <CheckIcon data-icon="inline-start" /> : <CopyIcon data-icon="inline-start" />}
          {copied ? t("common.copied") : t("common.copy")}
        </Button>
        <a href={mailtoHref(draft.subject, draft.body)} onClick={() => log("draft_opened")} className={cn(buttonVariants({ variant: "outline" }), "pointer-coarse:h-9")}>
          <MailIcon data-icon="inline-start" />
          {t("draft.openMail")}
        </a>
      </div>
      <p className="text-xs text-muted-foreground">{t("draft.noSend")}</p>
    </div>
  );
}
