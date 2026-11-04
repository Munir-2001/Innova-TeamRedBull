import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { canAccess, ROUTE_ROLES } from "@/lib/roles";

const APP_DIR = path.resolve(import.meta.dirname, "../../src/app/(app)");

function pages(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return pages(full);
    return name === "page.tsx" ? [full] : [];
  });
}

function routeOf(file: string): string {
  const rel = path.relative(APP_DIR, path.dirname(file)).split(path.sep).filter(Boolean);
  return `/${rel.filter((seg) => !seg.startsWith("(")).join("/")}`;
}

describe("every app page is guarded", () => {
  const files = pages(APP_DIR);

  it("finds the app pages", () => {
    expect(files.length).toBeGreaterThanOrEqual(7);
  });

  it.each(files.map((f) => [routeOf(f), f]))("%s calls a guard covering its route", (route, file) => {
    const source = readFileSync(file, "utf8");
    const guard = /requireAccess\("([^"]+)"\)/.exec(source)?.[1];
    if (!guard) {
      expect(source, `${file} must call requireAccess(...) or requireUser()`).toContain("requireUser()");
      return;
    }
    // The guarded path is the page route itself, or its parent for dynamic segments.
    const staticRoute = route.replace(/\/\[[^\]]+\]/g, "");
    expect(staticRoute === guard || staticRoute.startsWith(`${guard}/`) || route === guard, `${route} guarded by ${guard}`).toBe(true);
    expect(Object.keys(ROUTE_ROLES).some((r) => canAccess(guard, "admin") && (guard === r || guard.startsWith(`${r}/`)))).toBe(true);
  });
});
