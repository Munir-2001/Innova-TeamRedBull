"use client";

import { ChevronsUpDownIcon } from "lucide-react";
import { useState } from "react";

import { buttonVariants } from "@/components/ui/button";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

/** A searchable multi-select (shadcn Popover + Command): the chosen values, toggled in a list. */
export function MultiSelect({
  options,
  value,
  onChange,
  label,
  placeholder,
  searchPlaceholder,
  empty,
  summary,
  selectedLabel,
}: {
  options: readonly string[];
  value: readonly string[];
  onChange: (next: string[]) => void;
  /** accessible name of the trigger (followed by its visible text) */
  label: string;
  placeholder: string;
  searchPlaceholder: string;
  empty: string;
  /** trigger text when values are chosen, e.g. "3 suppliers" */
  summary: (n: number) => string;
  /** screen-reader word after a chosen option ("selected") */
  selectedLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const chosen = new Set(value);
  const shown = value.length ? summary(value.length) : placeholder;

  function toggle(option: string) {
    const next = chosen.has(option) ? value.filter((v) => v !== option) : [...value, option];
    onChange([...next].sort());
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label={`${label}: ${shown}`}
        className={cn(buttonVariants({ variant: "outline" }), "w-56 justify-between font-normal pointer-coarse:h-9")}
      >
        <span className={cn("truncate", value.length === 0 && "text-muted-foreground")}>{shown}</span>
        <ChevronsUpDownIcon className="size-4 opacity-50" aria-hidden />
      </PopoverTrigger>
      <PopoverContent className="w-64 p-0" align="start">
        <Command>
          <CommandInput placeholder={searchPlaceholder} />
          <CommandList>
            <CommandEmpty>{empty}</CommandEmpty>
            <CommandGroup>
              {options.map((option) => (
                <CommandItem key={option} value={option} onSelect={() => toggle(option)} data-checked={chosen.has(option)}>
                  <span className="font-mono">{option}</span>
                  {chosen.has(option) ? <span className="sr-only">{selectedLabel}</span> : null}
                </CommandItem>
              ))}
            </CommandGroup>
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
