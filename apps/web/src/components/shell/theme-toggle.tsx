"use client";

import { MonitorIcon, MoonIcon, SunIcon } from "lucide-react";
import { useTheme } from "next-themes";
import { useSyncExternalStore } from "react";

import { cn } from "@/lib/utils";

const OPTIONS = [
  { value: "light", label: "Light", Icon: SunIcon },
  { value: "dark", label: "Dark", Icon: MoonIcon },
  { value: "system", label: "System", Icon: MonitorIcon },
] as const;

const subscribe = () => () => {};

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const { theme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(subscribe, () => true, () => false);
  const current = mounted ? theme : undefined;
  if (compact) {
    const next = OPTIONS.find((o) => o.value === (current === "dark" ? "light" : "dark")) ?? OPTIONS[1];
    return (
      <button
        type="button"
        aria-label={`Switch to ${next.label.toLowerCase()} theme`}
        title={`Switch to ${next.label.toLowerCase()} theme`}
        onClick={() => setTheme(next.value)}
        className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-sidebar-foreground"
      >
        <next.Icon className="size-3.5" strokeWidth={1.5} />
      </button>
    );
  }
  return (
    <div role="radiogroup" aria-label="Theme" className="flex items-center gap-0.5 rounded-lg bg-sidebar-accent p-0.5 max-md:flex-col">
      {OPTIONS.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={current === value}
          aria-label={label}
          title={label}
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
