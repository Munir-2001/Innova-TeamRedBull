"use client";

import { BookmarkIcon, ChevronDownIcon, XIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, useSyncExternalStore, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useT } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

export type ChipOption = { value: string; label: string };
export type ChipDef =
  | { kind: "segmented"; param: string; label: string; options: ChipOption[]; defaultValue: string; showLabel?: boolean }
  | { kind: "multi"; param: string; label: string; options: ChipOption[] }
  | { kind: "single"; param: string; label: string; options: ChipOption[] };

const chipClass =
  "inline-flex h-8 items-center gap-1.5 rounded-md border border-dashed pointer-coarse:h-10 bg-background px-2.5 text-sm font-medium text-muted-foreground shadow-xs transition-colors hover:bg-accent hover:text-foreground data-[on=true]:border-solid data-[on=true]:text-foreground";

/** Filter chips backed by the URL, so every view (and replay date) is shareable. */
export function FilterChips({ chips, viewsKey }: { chips: ChipDef[]; viewsKey?: string }) {
  const t = useT();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pending, startTransition] = useTransition();

  function update(mutate: (p: URLSearchParams) => void) {
    const next = new URLSearchParams(params.toString());
    mutate(next);
    next.delete("line");
    const qs = next.toString();
    startTransition(() => router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false }));
  }

  const managed = chips.map((c) => c.param);
  const anyActive = chips.some((c) => c.kind !== "segmented" && params.getAll(c.param).length > 0);

  return (
    <div className={cn("flex flex-wrap items-center gap-2", pending && "opacity-70")} aria-busy={pending}>
      {chips.map((chip) =>
        chip.kind === "segmented" ? (
          <div key={chip.param} className="inline-flex items-center gap-1.5">
          {chip.showLabel ? (
            <span aria-hidden className="text-xs font-medium text-muted-foreground">
              {chip.label}
            </span>
          ) : null}
          <div role="group" aria-label={chip.label} className="inline-flex h-8 items-stretch gap-0.5 rounded-lg bg-muted p-0.5 pointer-coarse:h-10">
            {chip.options.map((o) => {
              const current = params.get(chip.param) ?? chip.defaultValue;
              return (
                <button
                  key={o.value}
                  type="button"
                  aria-pressed={current === o.value}
                  onClick={() =>
                    update((p) => (o.value === chip.defaultValue ? p.delete(chip.param) : p.set(chip.param, o.value)))
                  }
                  className={cn(
                    "rounded-md px-2.5 text-sm font-medium text-muted-foreground transition-all hover:text-foreground",
                    current === o.value && "bg-background text-foreground shadow-xs",
                  )}
                >
                  {o.label}
                </button>
              );
            })}
          </div>
          </div>
        ) : (
          <ChipMenu key={chip.param} chip={chip} values={params.getAll(chip.param)} onChange={(values) =>
            update((p) => {
              p.delete(chip.param);
              values.forEach((v) => p.append(chip.param, v));
            })
          } />
        ),
      )}
      {anyActive ? (
        <button
          type="button"
          onClick={() => update((p) => chips.filter((c) => c.kind !== "segmented").forEach((c) => p.delete(c.param)))}
          className="inline-flex h-7 items-center gap-1 px-1.5 text-sm text-muted-foreground hover:text-foreground"
        >
          <XIcon className="size-3.5" /> {t("chips.clear")}
        </button>
      ) : null}
      {viewsKey ? (
        <SavedViews
          storageKey={viewsKey}
          current={params}
          managed={managed}
          onApply={(saved) =>
            update((p) => {
              managed.forEach((m) => p.delete(m));
              new URLSearchParams(saved).forEach((v, k) => p.append(k, v));
            })
          }
        />
      ) : null}
    </div>
  );
}

function ChipMenu({
  chip,
  values,
  onChange,
}: {
  chip: Extract<ChipDef, { kind: "multi" | "single" }>;
  values: string[];
  onChange: (values: string[]) => void;
}) {
  const t = useT();
  const on = values.length > 0;
  const summary = !on
    ? ""
    : values.length === 1
      ? (chip.options.find((o) => o.value === values[0])?.label ?? values[0])
      : `${values.length}`;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger data-on={on} className={chipClass}>
        {chip.label}
        {on ? <span className="max-w-32 truncate font-medium text-foreground">: {summary}</span> : null}
        <ChevronDownIcon className="size-3.5" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 w-56">
        <DropdownMenuGroup>
          <DropdownMenuLabel>{chip.label}</DropdownMenuLabel>
          {chip.kind === "multi" ? (
            chip.options.map((o) => (
              <DropdownMenuCheckboxItem
                key={o.value}
                checked={values.includes(o.value)}
                onCheckedChange={(checked) =>
                  onChange(checked ? [...values, o.value] : values.filter((v) => v !== o.value))
                }
              >
                {o.label}
              </DropdownMenuCheckboxItem>
            ))
          ) : (
            <DropdownMenuRadioGroup value={values[0] ?? ""} onValueChange={(v) => onChange(v ? [String(v)] : [])}>
              <DropdownMenuRadioItem value="">{t("chips.any")}</DropdownMenuRadioItem>
              {chip.options.map((o) => (
                <DropdownMenuRadioItem key={o.value} value={o.value}>
                  {o.label}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          )}
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

type SavedView = { name: string; query: string };

function readViews(key: string): SavedView[] {
  try {
    const raw = window.localStorage.getItem(key);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? (parsed as SavedView[]).filter((v) => typeof v?.name === "string") : [];
  } catch {
    return [];
  }
}

const listeners = new Set<() => void>();
const cache = new Map<string, { raw: string | null; views: SavedView[] }>();
function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}
function snapshot(key: string): SavedView[] {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(key);
  } catch {
    raw = null;
  }
  const hit = cache.get(key);
  if (hit && hit.raw === raw) return hit.views;
  const views = readViews(key);
  cache.set(key, { raw, views });
  return views;
}
const NO_VIEWS: SavedView[] = [];

/** Per-viewer saved filter combinations (browser storage; a convenience, not shared). */
function SavedViews({
  storageKey,
  current,
  managed,
  onApply,
}: {
  storageKey: string;
  current: URLSearchParams;
  managed: string[];
  onApply: (query: string) => void;
}) {
  const t = useT();
  const views = useSyncExternalStore(subscribe, () => snapshot(storageKey), () => NO_VIEWS);
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");

  function save(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = name.trim().slice(0, 40);
    if (!trimmed) return;
    const query = new URLSearchParams();
    current.forEach((v, k) => managed.includes(k) && query.append(k, v));
    const next = [...views.filter((v) => v.name !== trimmed), { name: trimmed, query: query.toString() }];
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(next));
    } catch {
      // storage blocked (private window): the view simply is not remembered
    }
    listeners.forEach((l) => l());
    setNaming(false);
    setName("");
  }

  return (
    <>
    <Dialog open={naming} onOpenChange={setNaming}>
      <DialogContent className="sm:max-w-sm">
        <form onSubmit={save} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>{t("chips.saveView")}</DialogTitle>
          </DialogHeader>
          <Input autoFocus aria-label={t("chips.viewName")} placeholder={t("chips.viewPlaceholder")} value={name} onChange={(e) => setName(e.target.value)} />
          <DialogFooter>
            <Button type="submit" disabled={!name.trim()}>{t("common.save")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
    <DropdownMenu>
      <DropdownMenuTrigger className={chipClass}>
        <BookmarkIcon className="size-3.5" strokeWidth={1.5} /> {t("chips.views")}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-52">
        <DropdownMenuGroup>
          <DropdownMenuLabel>{t("chips.savedViews")}</DropdownMenuLabel>
          {views.length === 0 ? <div className="px-2 py-1.5 text-sm text-muted-foreground">{t("chips.none")}</div> : null}
          {views.map((v) => (
            <DropdownMenuItem key={v.name} onClick={() => onApply(v.query)}>
              {v.name}
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => setNaming(true)}>{t("chips.saveCurrent")}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    </>
  );
}
