import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const APP_DIR = path.resolve(import.meta.dirname, "../../src/app");

function pages(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return pages(full);
    return name === "page.tsx" ? [full] : [];
  });
}

/** Only the sign-in and forbidden pages remain; every screen is the system/ui app at /ui. */
describe("system/web renders no screen of its own", () => {
  it("has the login and forbidden pages only", () => {
    expect(pages(APP_DIR).map((f) => path.relative(APP_DIR, f)).sort()).toEqual(["forbidden/page.tsx", "login/page.tsx"]);
  });

  it("the forbidden page needs a signed-in user", () => {
    expect(readFileSync(path.join(APP_DIR, "forbidden/page.tsx"), "utf8")).toContain("requireUser()");
  });
});
