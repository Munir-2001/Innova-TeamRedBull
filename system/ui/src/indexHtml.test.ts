import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// the page the web app serves at /ui (Vite copies it into the build as is)
const html = readFileSync(resolve(__dirname, "../index.html"), "utf8");
const doc = new DOMParser().parseFromString(html, "text/html");

describe("index.html", () => {
  it("asks browsers never to machine-translate the app: it ships its own IT / EN labels", () => {
    expect(doc.documentElement.getAttribute("translate")).toBe("no");
    expect(doc.querySelector('meta[name="google"]')?.getAttribute("content")).toBe("notranslate");
  });
});
