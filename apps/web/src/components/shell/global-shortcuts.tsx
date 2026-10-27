"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";

import { matchShortcut, SEQUENCE_TIMEOUT_MS, shortcutsBlocked } from "@/lib/shortcuts";

import { useShell } from "./shell-context";
import { useAsOfHref } from "./use-as-of-href";

export function GlobalShortcuts() {
  const router = useRouter();
  const href = useAsOfHref();
  const { setPaletteOpen } = useShell();
  const pending = useRef<{ g: boolean; at: number }>({ g: false, at: 0 });

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const isPalette = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
      if (!isPalette && shortcutsBlocked(event)) return;
      const fresh = pending.current.g && Date.now() - pending.current.at < SEQUENCE_TIMEOUT_MS;
      const { action, pendingG } = matchShortcut(
        event.key,
        { meta: event.metaKey, ctrl: event.ctrlKey, alt: event.altKey },
        fresh,
      );
      pending.current = { g: pendingG, at: Date.now() };
      if (!action) return;
      event.preventDefault();
      if (action.type === "palette") setPaletteOpen(true);
      else router.push(href(action.href));
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router, href, setPaletteOpen]);

  return null;
}
