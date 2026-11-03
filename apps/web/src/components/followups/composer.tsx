"use client";

import { MailIcon, MailOpenIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { FollowUp } from "@/lib/api/schemas";
import { formatDate, formatNumber } from "@/lib/format";
import { useT } from "@/lib/i18n/client";

export type ComposerDraft = Pick<FollowUp, "trigger_label" | "line" | "language" | "subject" | "body" | "facts" | "thread">;

/** Facts that must appear unchanged in the text; flagged when an edit drops one. */
export function missingFacts(draft: Pick<FollowUp, "facts">, body: string): string[] {
  const { facts } = draft;
  const required: [string, string][] = [
    ["PO", facts.po],
    ["item", facts.item],
  ];
  return required.filter(([, value]) => !body.includes(value)).map(([label]) => label);
}

/** Side by side: draft editor left; thread context and the facts used right. */
export function Composer({
  draft,
  open,
  onOpenChange,
  onApprove,
}: {
  draft: ComposerDraft;
  /** Kept for callers; dates are shown absolute (dd/mm/yyyy), so it is not needed. */
  asOf?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onApprove: (edited: { subject: string; body: string }) => void;
}) {
  const t = useT();
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const missing = missingFacts(draft, `${subject}\n${body}`);
  const facts: [string, string][] = [
    [t("followups.factPoLine"), draft.facts.po],
    [t("followups.factLine"), draft.facts.line],
    [t("followups.factItem"), draft.facts.item],
    [t("followups.factQty"), formatNumber(draft.facts.qty, t.locale)],
    [t("followups.factNeedDate"), formatDate(draft.facts.need_date)],
    [t("followups.factLastPromise"), draft.facts.last_promise ? formatDate(draft.facts.last_promise) : t("followups.none")],
  ];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] gap-0 overflow-hidden p-0 sm:max-w-5xl">
        <div className="grid max-h-[90dvh] grid-cols-1 md:grid-cols-[1fr_340px]">
          <form
            className="flex min-h-0 flex-col gap-4 overflow-y-auto p-6"
            onSubmit={(e) => {
              e.preventDefault();
              onApprove({ subject, body });
            }}
          >
            <div className="flex flex-col gap-1">
              <DialogTitle>{draft.trigger_label}</DialogTitle>
              <DialogDescription>
                {draft.line.display} · {draft.line.supplier.name ?? draft.line.supplier.account} · {draft.language.toUpperCase()}
              </DialogDescription>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="composer-subject">{t("followups.subject")}</Label>
              <Input id="composer-subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
            </div>
            <div className="flex flex-1 flex-col gap-1.5">
              <Label htmlFor="composer-body">{t("followups.message")}</Label>
              <Textarea
                id="composer-body"
                value={body}
                onChange={(e) => setBody(e.target.value)}
                className="min-h-72 flex-1 font-sans leading-relaxed"
              />
            </div>
            {missing.length ? (
              <p role="alert" className="text-sm text-late">
                {t("followups.missing", {
                  facts: missing.map((m) => t(m === "PO" ? "followups.fact.PO" : "followups.fact.item")).join(t("followups.and")),
                })}
              </p>
            ) : null}
            <div className="flex items-center gap-2">
              <Button type="submit" disabled={missing.length > 0}>
                {t("followups.approve")}
              </Button>
              <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                {t("common.cancel")}
              </Button>
              <span className="ml-auto text-xs text-muted-foreground">{t("followups.previewPhase3")}</span>
            </div>
          </form>
          <aside className="flex min-h-0 flex-col gap-5 overflow-y-auto border-t bg-muted/40 p-6 md:border-t-0 md:border-l">
            <section className="flex flex-col gap-2">
              <h3 className="text-sm font-medium text-muted-foreground">{t("followups.factsUsed")}</h3>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
                {facts.map(([label, value]) => (
                  <div key={label} className="contents">
                    <dt className="text-muted-foreground">{label}</dt>
                    <dd className="font-mono tabular-nums">{value}</dd>
                  </div>
                ))}
              </dl>
            </section>
            <section className="flex flex-col gap-2">
              <h3 className="text-sm font-medium text-muted-foreground">{t("followups.thread")}</h3>
              {draft.thread.length ? (
                <ol className="flex flex-col gap-3">
                  {draft.thread.map((m) => {
                    const inbound = m.direction === "supplier_to_innova";
                    const Icon = inbound ? MailOpenIcon : MailIcon;
                    return (
                      <li key={m.email_id} className="flex gap-2 text-sm">
                        <Icon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" strokeWidth={1.5} aria-label={inbound ? t("followups.supplier") : t("followups.innova")} />
                        <div className="flex flex-col">
                          <span className="text-xs text-muted-foreground tabular-nums">{formatDate(m.sent_at.slice(0, 10))}</span>
                          <span>{m.summary ?? "—"}</span>
                        </div>
                      </li>
                    );
                  })}
                </ol>
              ) : (
                <p className="text-sm text-muted-foreground">{t("followups.noEarlier")}</p>
              )}
            </section>
          </aside>
        </div>
      </DialogContent>
    </Dialog>
  );
}
