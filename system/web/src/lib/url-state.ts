/**
 * Shallow URL updates (no server round trip). Next.js syncs native history calls with
 * useSearchParams, so the sheet can open/close without re-rendering the page on the server.
 */
export function setSearchParam(key: string, value: string | null): void {
  const url = new URL(window.location.href);
  if (value === null) url.searchParams.delete(key);
  else url.searchParams.set(key, value);
  window.history.replaceState(null, "", `${url.pathname}${url.search}`);
}
