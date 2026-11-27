import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DAY_POLL_MS, ERROR_CODES, api, type ErrorCode } from "../api/client";
import { ui } from "../labels";
import { ErrorState, Loading, errorText } from "./States";

const ROUTE = { page: "event", key: "announced-22", asOf: "2026-11-20", mode: "announced" } as const;

describe("ErrorState: each code has a message and a way out", () => {
  it.each([
    ["after_data", "This day is after the data. Pick a day up to 30/12/2025.", "link", "Go to 30/12/2025", "#/events/announced-22?as_of=2025-12-30"],
    ["bad_as_of", "This day is not valid. Pick a day up to 30/12/2025.", "link", "Go to 30/12/2025", "#/events/announced-22?as_of=2025-12-30"],
    ["not_found", "This item is no longer on the day's list.", "link", "Back to Supplier follow-up", "#/?as_of=2026-11-20"],
    ["changed", "The data changed since this page was loaded. Reload it before deciding.", "button", "Reload", null],
    ["data_unavailable", "The data is not available right now.", "button", "Try again", null],
    ["timeout", "The answer took too long.", "button", "Try again", null],
    ["network", "The server could not be reached.", "button", "Try again", null],
    ["agent_error", "Something went wrong on the server.", "button", "Try again", null],
    ["forbidden", "Your role may not do this.", null, null, null],
  ] as const)("%s", async (code, text, role, name, href) => {
    const onRetry = vi.fn();
    render(<ErrorState code={code} lang="en" lastDay="2025-12-30" route={ROUTE} onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent(text);
    if (role === "link") expect(screen.getByRole("link", { name: name! })).toHaveAttribute("href", href!);
    if (role === "button") {
      await userEvent.click(screen.getByRole("button", { name: name! }));
      expect(onRetry).toHaveBeenCalledTimes(1);
    }
    if (role === null) {
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.queryByRole("button")).toBeNull();
    }
  });

  it("every code has a text in both languages", () => {
    for (const code of ERROR_CODES) {
      for (const lang of ["it", "en"] as const) {
        expect(errorText(code as ErrorCode, lang, "2025-12-30").length, `${code} ${lang}`).toBeGreaterThan(10);
      }
    }
  });
});

describe("Loading while the agent computes the day (#51)", () => {
  it("says the day is computing, then goes back to plain loading", async () => {
    vi.useFakeTimers();
    try {
      const states = ["computing", "ready"];
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          const body = url.includes("/day-status") ? { as_of: "2025-06-16", mode: "announced", state: states.shift() } : { items: [] };
          return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
        }),
      );
      render(<Loading lang="en" />);
      expect(screen.getByRole("status")).toHaveTextContent("Loading…");
      const events = api.events("2025-06-16", "announced");
      await act(() => vi.advanceTimersByTimeAsync(0));
      expect(screen.getByRole("status")).toHaveTextContent("Computing this day (16/06/2025)…");
      await act(() => vi.advanceTimersByTimeAsync(DAY_POLL_MS));
      await act(() => events);
      expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });
});

describe("the dictionary", () => {
  it("has the same keys in both languages", () => {
    expect(Object.keys(ui.it).sort()).toEqual(Object.keys(ui.en).sort());
  });

  it("no label speaks of sending, except the lines that say nothing is sent", () => {
    const sending = /\b(sent|send|sends|sending|invia\w*)\b/i;
    for (const lang of ["it", "en"] as const) {
      const hits = Object.entries(ui[lang]).filter(([, text]) => sending.test(text));
      expect(hits.map(([key]) => key)).toEqual(["nothingSent", "assistantFooter"]);
    }
  });
});
