/**
 * The viewer's display choices (theme, text size, a collapsed navigation), kept in this browser.
 * Only these three keys and these values are ever written: no API data goes into browser storage
 * (the lint forbids storage everywhere else). Storage may be blocked: then the defaults apply.
 */
export const ZOOMS = [1, 1.1, 1.25, 1.4, 1.5] as const;
export type Theme = "light" | "dark";

const KEYS = { theme: "innova-theme", zoom: "innova-zoom", nav: "innova-nav" } as const;

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null; // storage blocked (private mode, policy): the default applies
  }
}

function write(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // storage blocked: the choice lasts until the page is reloaded
  }
}

export function loadTheme(): Theme {
  return read(KEYS.theme) === "dark" ? "dark" : "light";
}

export function saveTheme(theme: Theme): void {
  write(KEYS.theme, theme);
}

export function loadZoom(): number {
  const z = Number(read(KEYS.zoom) ?? "1.25");
  return (ZOOMS as readonly number[]).includes(z) ? z : 1.25;
}

export function saveZoom(zoom: number): void {
  if ((ZOOMS as readonly number[]).includes(zoom)) write(KEYS.zoom, String(zoom));
}

/** The navigation collapsed to its icon rail (wide screens; phones always start with it hidden). */
export function loadNavCollapsed(): boolean {
  return read(KEYS.nav) === "collapsed";
}

export function saveNavCollapsed(collapsed: boolean): void {
  write(KEYS.nav, collapsed ? "collapsed" : "expanded");
}
