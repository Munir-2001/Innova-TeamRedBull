/** Pure key-sequence matcher for the global shortcuts (g t, g r, …, /, ⌘K). */

export type ShortcutAction = { type: "go"; href: string } | { type: "palette" };

const GO: Record<string, string> = {
  t: "/",
  r: "/orders",
  c: "/customers",
  f: "/followups",
  i: "/inbox",
  s: "/suppliers",
};
export const SEQUENCE_TIMEOUT_MS = 800;

export function isTypingTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as HTMLElement).tagName !== "string") return false;
  const el = target as HTMLElement;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

const OVERLAY = '[role="dialog"],[role="alertdialog"],[role="menu"],[role="listbox"]';

/** Single-key shortcuts must not fire while typing, inside overlays, or while one is open. */
export function shortcutsBlocked(event: Pick<KeyboardEvent, "target" | "repeat" | "defaultPrevented">, doc: Document = document): boolean {
  if (event.repeat || event.defaultPrevented || isTypingTarget(event.target)) return true;
  const el = event.target as HTMLElement | null;
  if (el && typeof el.closest === "function" && el.closest(OVERLAY)) return true;
  return doc.querySelector(OVERLAY) !== null;
}

export function matchShortcut(
  key: string,
  modifiers: { meta: boolean; ctrl: boolean; alt: boolean },
  pendingG: boolean,
): { action: ShortcutAction | null; pendingG: boolean } {
  if ((modifiers.meta || modifiers.ctrl) && key.toLowerCase() === "k") return { action: { type: "palette" }, pendingG: false };
  if (modifiers.meta || modifiers.ctrl || modifiers.alt) return { action: null, pendingG: false };
  if (pendingG) {
    const href = GO[key.toLowerCase()];
    return { action: href ? { type: "go", href } : null, pendingG: false };
  }
  if (key === "g") return { action: null, pendingG: true };
  if (key === "/") return { action: { type: "palette" }, pendingG: false };
  return { action: null, pendingG: false };
}
