import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/** The sign-in and forbidden pages' colours (src/app/auth.css, in the look of system/ui). */
const css = readFileSync(join(__dirname, "../../src/app/auth.css"), "utf8");
const root = css.match(/:root\s*\{([^}]*)\}/)?.[1] ?? "";
const tokens = Object.fromEntries([...root.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})\s*;/gi)].map((m) => [m[1], m[2]]));

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const WHITE = "#ffffff";

describe("auth page colours reach WCAG AA (4.5:1)", () => {
  it.each([
    ["ink", WHITE],
    ["muted", WHITE],
    ["green", WHITE],
    ["green-dark", WHITE],
    ["high", WHITE],
    ["ink", "green-soft"],
  ])("%s on %s", (fg, bg) => {
    const ground = bg.startsWith("#") ? bg : tokens[bg];
    expect(tokens[fg], `--${fg}`).toBeDefined();
    expect(ground, `--${bg}`).toBeDefined();
    expect(contrast(tokens[fg], ground)).toBeGreaterThanOrEqual(4.5);
  });

  it("white button text on the green", () => {
    expect(contrast(WHITE, tokens.green)).toBeGreaterThanOrEqual(4.5);
  });
});
