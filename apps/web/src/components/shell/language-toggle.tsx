"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";

import { LOCALES, type Locale } from "@/lib/i18n/config";
import { saveLocale, useLocale, useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/** IT / EN: the choice goes to a cookie, then the server components render again in it. */
export function LanguageToggle() {
  const locale = useLocale();
  const t = useT();
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  function choose(next: Locale) {
    if (next === locale) return;
    saveLocale(next);
    startTransition(() => router.refresh());
  }

  return (
    <div
      role="radiogroup"
      aria-label={t("lang.label")}
      aria-busy={pending}
      className={cn("inline-flex h-8 items-stretch gap-0.5 rounded-lg bg-muted p-0.5 pointer-coarse:h-10", pending && "opacity-70")}
    >
      {LOCALES.map((value) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={locale === value}
          aria-label={t(`lang.${value}`)}
          title={t(`lang.${value}`)}
          onClick={() => choose(value)}
          className={cn(
            "min-w-8 rounded-md px-2 text-xs font-medium uppercase pointer-coarse:min-w-9 text-muted-foreground transition-all hover:text-foreground",
            locale === value && "bg-background text-foreground shadow-xs",
          )}
        >
          {value}
        </button>
      ))}
    </div>
  );
}
