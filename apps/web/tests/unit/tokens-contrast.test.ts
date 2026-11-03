import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "../../src/app/globals.css"), "utf8");

function block(selector: RegExp): Record<string, string> {
  const match = css.match(selector);
  if (!match) throw new Error(`theme block not found: ${selector}`);
  const body = match[1];
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6})\s*;/gi)].map((m) => [m[1], m[2]]));
}

const light = block(/:root,\s*\.light\s*\{([^}]*)\}/);
const dark = { ...light, ...block(/\n\.dark\s*\{([^}]*)\}/) };

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** [text token, ground token] pairs that must reach WCAG AA for body text (4.5:1). */
const TEXT_PAIRS: [string, string][] = [
  ["foreground", "background"],
  ["foreground", "card"],
  ["foreground", "selected"],
  ["muted-foreground", "background"],
  ["muted-foreground", "card"],
  ["muted-foreground", "muted"],
  ["primary", "background"],
  ["primary", "card"],
  ["primary-foreground", "primary"],
  ["ok", "card"],
  ["risk", "card"],
  ["late", "card"],
  ["wait", "card"],
  ["idle", "card"],
  ["sidebar-foreground", "sidebar"],
  ["replay-foreground", "replay"],
  ["popover-foreground", "popover"],
  ["primary", "selected"],
  ["sidebar-foreground", "sidebar-accent"],
  ["muted-foreground", "sidebar"],
];

/** A tone's pill: 11% of the tone over the card (`tint-*`), blended per sRGB channel. */
function tint(tone: string, ground: string, share = 0.11): string {
  const channel = (hex: string, i: number) => parseInt(hex.slice(i, i + 2), 16);
  const mixed = [1, 3, 5].map((i) => Math.round(share * channel(tone, i) + (1 - share) * channel(ground, i)));
  return `#${mixed.map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}

/** Tones whose text sits on their own pale tint (urgency pills, state pills). */
const TINT_TONES = ["ok", "risk", "late", "wait", "idle", "destructive"];

describe.each([
  ["light", light],
  ["dark", dark],
])("%s theme tokens", (_name, theme) => {
  it.each(TEXT_PAIRS)("%s on %s reaches 4.5:1", (fg, bg) => {
    expect(theme[bg], `--${bg} missing or not a hex colour`).toBeDefined();
    expect(theme[fg], `--${fg} missing`).toBeDefined();
    expect(contrast(theme[fg], theme[bg])).toBeGreaterThanOrEqual(4.5);
  });

  it.each(TINT_TONES)("%s text on its own tint reaches 4.5:1", (tone) => {
    expect(contrast(theme[tone], tint(theme[tone], theme.card))).toBeGreaterThanOrEqual(4.5);
  });

  it("muted text on a hovered row (muted at 60%) reaches 4.5:1", () => {
    expect(contrast(theme["muted-foreground"], tint(theme.muted, theme.card, 0.6))).toBeGreaterThanOrEqual(4.5);
  });

  it("the primary action stands out against the page (3:1)", () => {
    expect(contrast(theme.primary, theme.background)).toBeGreaterThanOrEqual(3);
  });
});
