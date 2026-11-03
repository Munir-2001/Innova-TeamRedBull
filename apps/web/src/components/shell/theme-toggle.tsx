"use client";

import { MonitorIcon, MoonIcon, SunIcon } from "lucide-react";
import { useTheme } from "next-themes";
import { useSyncExternalStore } from "react";

import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

const OPTIONS = [
  { value: "light", label: "theme.light", lower: "theme.lightLower", Icon: SunIcon },
  { value: "dark", label: "theme.dark", lower: "theme.darkLower", Icon: MoonIcon },
  { value: "system", label: "theme.system", lower: "theme.system", Icon: MonitorIcon },
] as const;

const subscribe = () => () => {};

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const t = useT();
  const { theme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(subscribe, () => true, () => false);
  const current = mounted ? theme : undefined;
  if (compact) {
    const next = OPTIONS.find((o) => o.value === (current === "dark" ? "light" : "dark")) ?? OPTIONS[1];
    return (
      <button
        type="button"
        aria-label={t("theme.switchTo", { theme: t(next.lower) })}
        title={t("theme.switchTo", { theme: t(next.lower) })}
        onClick={() => setTheme(next.value)}
        className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-sidebar-foreground"
      >
        <next.Icon className="size-3.5" strokeWidth={1.5} />
      </button>
    );
  }
  return (
    <div role="radiogroup" aria-label={t("theme.label")} className="flex items-center gap-0.5 rounded-lg bg-sidebar-accent p-0.5 max-md:flex-col">
      {OPTIONS.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={current === value}
          aria-label={t(label)}
          title={t(label)}
          onClick={() => setTheme(value)}
          className={cn(
            "flex size-6 items-center justify-center rounded-md text-muted-foreground transition-all hover:text-sidebar-foreground",
            current === value && "bg-background text-foreground shadow-xs",
          )}
        >
          <Icon className="size-3.5" strokeWidth={1.5} />
        </button>
      ))}
    </div>
  );
}
