"use client";

import { MoonIcon, SunIcon } from "lucide-react";
import { useTheme } from "next-themes";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from "@/components/ui/command";
import type { SearchResult } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import type { NavItem } from "@/lib/nav";

import { useShell } from "./shell-context";
import { useAsOfHref } from "./use-as-of-href";

const EMPTY: SearchResult = { lines: [], suppliers: [], items: [] };
const DEBOUNCE_MS = 150;

export function CommandPalette({ nav }: { nav: readonly NavItem[] }) {
  const t = useT();
  const { paletteOpen, setPaletteOpen, asOf } = useShell();
  const href = useAsOfHref();
  const router = useRouter();
  const { resolvedTheme, setTheme } = useTheme();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResult>(EMPTY);

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await fetch(`/api/search?q=${encodeURIComponent(q)}&as_of=${asOf}`, {
          signal: controller.signal,
        });
        if (response.ok) setResult((await response.json()) as SearchResult);
      } catch {
        // aborted or offline: keep the previous results
      }
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, asOf]);

  function close() {
    setPaletteOpen(false);
    setQuery("");
    setResult(EMPTY);
  }

  function go(path: string) {
    close();
    router.push(href(path));
  }

  // Server results are already matched; only the static commands are filtered here.
  const q = query.trim().toLowerCase();
  const shown = q.length >= 2 ? result : EMPTY;
  const navShown = q ? nav.filter((item) => item.label.toLowerCase().includes(q)) : nav;
  const themeLabel = t("theme.switchTo", { theme: t(resolvedTheme === "dark" ? "theme.lightLower" : "theme.darkLower") });
  const showTheme = !q || "theme dark light".includes(q) || themeLabel.toLowerCase().includes(q);
  return (
    <CommandDialog
      open={paletteOpen}
      onOpenChange={(open) => (open ? setPaletteOpen(true) : close())}
      title={t("palette.title")}
      description={t("palette.description")}
    >
      <Command shouldFilter={false}>
      <CommandInput placeholder={t("palette.placeholder")} value={query} onValueChange={setQuery} />
      <CommandList>
        <CommandEmpty>{t("palette.empty")}</CommandEmpty>
        {shown.lines.length ? (
          <CommandGroup heading={t("palette.lines")}>
            {shown.lines.map((line) => (
              <CommandItem key={line.key} value={`line ${line.display} ${line.item.code}`} onSelect={() => go(`/orders?line=${line.key}`)}>
                <span className="font-mono">{line.display}</span>
                <span className="truncate text-muted-foreground">
                  {line.item.code} · {line.supplier.name ?? line.supplier.account}
                </span>
              </CommandItem>
            ))}
          </CommandGroup>
        ) : null}
        {shown.suppliers.length ? (
          <CommandGroup heading={t("palette.suppliers")}>
            {shown.suppliers.map((s) => (
              <CommandItem key={s.account} value={`supplier ${s.account} ${s.name ?? ""}`} onSelect={() => go(`/orders?scope=open&supplier=${encodeURIComponent(s.account)}`)}>
                <span className="font-mono">{s.account}</span>
                <span className="truncate text-muted-foreground">{s.name}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        ) : null}
        {shown.items.length ? (
          <CommandGroup heading={t("palette.items")}>
            {shown.items.map((item) => (
              <CommandItem key={item.code} value={`item ${item.code} ${item.description ?? ""}`} onSelect={() => go(`/orders?scope=open&q=${encodeURIComponent(item.code)}`)}>
                <span className="font-mono">{item.code}</span>
                <span className="truncate text-muted-foreground">{item.description}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        ) : null}
        <CommandGroup heading={t("palette.goTo")}>
          {navShown.map((item) => (
            <CommandItem key={item.key} value={`go ${item.label}`} onSelect={() => go(item.href)}>
              {item.label}
              {item.shortcut ? <CommandShortcut>{item.shortcut}</CommandShortcut> : null}
            </CommandItem>
          ))}
          {showTheme ? (
            <CommandItem
              value="toggle theme dark light"
              onSelect={() => {
                setTheme(resolvedTheme === "dark" ? "light" : "dark");
                close();
              }}
            >
              {resolvedTheme === "dark" ? <SunIcon /> : <MoonIcon />}
              {themeLabel}
            </CommandItem>
          ) : null}
        </CommandGroup>
      </CommandList>
      </Command>
    </CommandDialog>
  );
}
