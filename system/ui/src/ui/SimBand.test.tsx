import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../api/client";
import type { SimInfo } from "../api/engine";
import { makeMe } from "../test/fixtures";
import { SimBand } from "./SimBand";

vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: Object.fromEntries(Object.keys(real.api).map((name) => [name, vi.fn()])) };
});

const mocked = vi.mocked(api);
const notify = vi.fn();
const onMoved = vi.fn();
const ROUTE = { page: "today", asOf: "2025-03-04", mode: "announced" } as const;
const RUN: SimInfo = {
  enabled: true,
  sim_id: "simtest01abc",
  start: "2025-03-01",
  end: "2025-03-31",
  status: "running",
  days_total: 31,
  days_done: 4,
  days: [{ day: "2025-03-04", events: 7, announced: 3, predicted: 4, high: 2, medium: 1, low: 4, link_by_hand: 0 }],
  day: "2025-03-04",
};

function show(canMove: boolean) {
  const me = makeMe({ sim: { id: RUN.enabled ? RUN.sim_id : "", day: "2025-03-04" }, can_move_clock: canMove });
  return render(<SimBand me={me} lang="en" route={ROUTE} notify={notify} onMoved={onMoved} />);
}

beforeEach(() => {
  for (const call of Object.values(mocked)) call.mockReset();
  notify.mockReset();
  onMoved.mockReset();
});

describe("simulation band", () => {
  it("names the run, its range, progress and the day's counts; no clock for a planner", async () => {
    mocked.sim.mockResolvedValue(RUN);
    show(false);
    const band = await screen.findByTestId("sim-band");
    expect(band).toHaveTextContent("Simulation simtest0");
    expect(band).toHaveTextContent("01/03/2025 → 31/03/2025");
    expect(band).toHaveTextContent("running · 4 of 31 days");
    expect(band).toHaveTextContent("7 items on this day, 2 high");
    expect(screen.queryByRole("button", { name: "Move the clock" })).toBeNull();
  });

  it("an admin moves the clock inside the run, and the app follows", async () => {
    mocked.sim.mockResolvedValue(RUN);
    mocked.moveClock.mockResolvedValue({ day: "2025-03-10" });
    show(true);
    const picker = await screen.findByLabelText("Simulated day");
    expect(picker).toHaveAttribute("min", "2025-03-01");
    expect(picker).toHaveAttribute("max", "2025-03-31");
    expect(screen.getByRole("button", { name: "Move the clock" })).toBeDisabled(); // same day
    await userEvent.clear(picker);
    await userEvent.type(picker, "2025-03-10");
    await userEvent.click(screen.getByRole("button", { name: "Move the clock" }));
    await waitFor(() => expect(onMoved).toHaveBeenCalledTimes(1));
    expect(mocked.moveClock).toHaveBeenCalledWith("2025-03-10");
    expect(notify).toHaveBeenCalledWith("Clock moved to 10/03/2025");
    expect(window.location.hash).toBe("#/?as_of=2025-03-10");
  });

  it("a refused move is said so", async () => {
    mocked.sim.mockResolvedValue(RUN);
    mocked.moveClock.mockRejectedValue(new ApiError("forbidden", 403));
    show(true);
    const picker = await screen.findByLabelText("Simulated day");
    await userEvent.clear(picker);
    await userEvent.type(picker, "2025-03-10");
    await userEvent.click(screen.getByRole("button", { name: "Move the clock" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role may not do this.");
    expect(onMoved).not.toHaveBeenCalled();
  });

  it("nothing while the API's simulation is off", async () => {
    mocked.sim.mockResolvedValue({ enabled: false });
    const { container } = show(true);
    await waitFor(() => expect(mocked.sim).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
