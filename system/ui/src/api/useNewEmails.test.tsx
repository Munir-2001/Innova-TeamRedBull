import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { NewMark } from "../ui/NewMark";
import { api } from "./client";
import type { Arrival, ArrivalsResponse } from "./engine";
import { emailIdOfEventKey, newEmailIds, newestOf, readSeen, resetSeen, timeOf, useNewEmails, writeSeen } from "./useNewEmails";

vi.mock("./client", async (original) => {
  const real = await original<typeof import("./client")>();
  return { ...real, api: { ...real.api, arrivals: vi.fn() } };
});
const arrivals = vi.mocked(api.arrivals);

function arrival(id: string, at: string, kind: Arrival["kind"] = "delay"): Arrival {
  return { email_id: id, kind, received_at: at, sent_date: "2025-06-18", n_events: 1, n_documents: 0 };
}
const DAY = "2025-06-18";

beforeEach(() => {
  resetSeen();
  arrivals.mockReset();
});

describe("which arrivals are new", () => {
  const items = [arrival("m-old", "2026-11-25T08:00:00"), arrival("m-a", "2026-11-27T08:00:00"), arrival("m-b", "2026-11-27T09:30:00")];

  it.each([
    // [last seen, new ids]
    [null, ["m-a", "m-b"]], // first visit: the 24 h before the newest arrival
    ["2026-11-27T08:00:00", ["m-b"]], // after the last seen arrival only
    ["2026-11-27T09:30:00", []], // nothing since
    ["2026-11-20T00:00:00", ["m-a", "m-b", "m-old"]], // a long absence: everything since
  ])("last seen %s -> %j", (seen, ids) => {
    expect([...newEmailIds(items, seen)].sort()).toEqual(ids);
  });

  it("is empty without arrivals and reads zone-less times as UTC", () => {
    expect(newEmailIds([], null).size).toBe(0);
    expect(newestOf(items)).toBe("2026-11-27T09:30:00");
    expect(timeOf("2026-11-27T09:30:00")).toBe(timeOf("2026-11-27T09:30:00Z"));
    expect(emailIdOfEventKey("m-abc|2|line|2025||1370|1")).toBe("m-abc");
  });

  it("keeps the newest time seen per screen, never an older one", () => {
    writeSeen("today", "2026-11-27T09:30:00");
    writeSeen("today", "2026-11-27T08:00:00");
    expect(readSeen("today")).toBe("2026-11-27T09:30:00");
    expect(readSeen("confirmations")).toBeNull();
  });
});

function Probe({ ids }: { ids: string[] }) {
  const isNew = useNewEmails("today", DAY);
  return (
    <ul>
      {ids.map((id) => (
        <li key={id} data-id={id}>
          {id}
          {isNew(id) && <NewMark lang="it" />}
        </li>
      ))}
    </ul>
  );
}

describe("useNewEmails on a screen", () => {
  it("marks the new rows, then remembers them as seen for the next visit", async () => {
    const answer: ArrivalsResponse = { as_of: DAY, available: true, items: [arrival("m-a", "2026-11-27T09:30:00")] };
    arrivals.mockResolvedValue(answer);
    const first = render(<Probe ids={["m-a", "m-z"]} />);
    expect(await screen.findByText("Nuovo")).toBeTruthy();
    expect(screen.getAllByTestId("new-mark")).toHaveLength(1);
    expect(arrivals).toHaveBeenCalledWith(DAY);
    first.unmount();
    render(<Probe ids={["m-a"]} />); // the next visit: already seen
    await vi.waitFor(() => expect(arrivals).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("new-mark")).toBeNull();
  });

  it("marks nothing without a listener or when the call fails", async () => {
    arrivals.mockResolvedValueOnce({ as_of: DAY, available: false, items: [] });
    const a = render(<Probe ids={["m-a"]} />);
    await vi.waitFor(() => expect(arrivals).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("new-mark")).toBeNull();
    a.unmount();
    arrivals.mockRejectedValueOnce(new Error("down"));
    render(<Probe ids={["m-a"]} />);
    await vi.waitFor(() => expect(arrivals).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("new-mark")).toBeNull();
  });

  it("labels the mark in English too", () => {
    render(<NewMark lang="en" />);
    expect(screen.getByText("New").getAttribute("title")).toMatch(/since you last opened/);
  });
});
