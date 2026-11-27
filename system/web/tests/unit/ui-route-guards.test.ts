import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const API_DIR = path.resolve(import.meta.dirname, "../../src/app/api/ui");

function routes(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return routes(full);
    return name === "route.ts" ? [full] : [];
  });
}

/** The session, Origin, capability and error-code checks live in `uiRoute`: no handler may skip it. */
describe("every /api/ui route handler is a uiRoute", () => {
  const files = routes(API_DIR);

  it("finds the handlers", () => {
    expect(files.length).toBeGreaterThanOrEqual(7);
  });

  it.each(files.map((f) => [path.relative(API_DIR, f), f]))("%s exports only uiRoute(...) handlers", (_name, file) => {
    const source = readFileSync(file, "utf8");
    const exports = source.split("\n").filter((line) => /^\s*export\b/.test(line));
    expect(exports.length).toBeGreaterThan(0);
    for (const line of exports) {
      expect(line, `${file}: ${line}`).toMatch(/^export const (GET|POST) = uiRoute(<[^>]+>)?\(/);
    }
    // only the wrapper and its handlers are imported: no direct agent client, no session code
    const imports = source.split("\n").filter((line) => line.startsWith("import "));
    expect(imports).toHaveLength(1);
    expect(imports[0]).toMatch(/from "@\/lib\/ui-api";$/);
  });

  /** POSTs whose check is not a capability: the read-only assistant (event screen), the
   * simulation clock (a role check in its handler), and signing out. */
  const OWN_CHECK = ["events/[key]/assistant/route.ts", "sim/clock/route.ts", "sign-out/route.ts"];

  it.each(files.map((f) => [path.relative(API_DIR, f), f]))("%s: a POST names a capability", (name, file) => {
    const source = readFileSync(file, "utf8");
    for (const line of source.split("\n").filter((l) => l.startsWith("export const POST"))) {
      expect(line).toContain('method: "POST"');
      if (!OWN_CHECK.includes(name)) expect(line).toContain("capability:");
    }
  });

  it.each(files.map((f) => [path.relative(API_DIR, f), f]))("%s: a data route names its screen", (name, file) => {
    const source = readFileSync(file, "utf8");
    // day-status gives a state, no data, and every screen with a day's run asks it (sales' customers too)
    if (["me/route.ts", "sim/route.ts", "sim/clock/route.ts", "sign-out/route.ts", "day-status/route.ts"].includes(name)) return;
    for (const line of source.split("\n").filter((l) => l.startsWith("export const"))) expect(line, name).toContain("screen:");
  });
});
