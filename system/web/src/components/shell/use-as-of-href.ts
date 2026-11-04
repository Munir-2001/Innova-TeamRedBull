"use client";

import { useCallback } from "react";

import { withAsOf } from "@/lib/asof";

import { useShell } from "./shell-context";

/** Builds internal links that keep the current replay date. */
export function useAsOfHref(): (href: string) => string {
  const { asOf, today } = useShell();
  return useCallback((href: string) => withAsOf(href, asOf, today), [asOf, today]);
}
