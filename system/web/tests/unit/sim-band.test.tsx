import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ReplayBanner } from "@/components/shell/replay-banner";
import { ShellProvider } from "@/components/shell/shell-context";
import { SimClock } from "@/components/shell/sim-clock";
import { LocaleProvider } from "@/lib/i18n/client";
import type { ShellSim } from "@/lib/sim";

let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => search,
}));
// the server action is not run here; only the rendering of the controls is checked
vi.mock("@/app/(app)/simulation/actions", () => ({ setSimClock: vi.fn() }));

const SIM: ShellSim = { simId: "7f3a2b9c00112233", start: "2025-06-14", end: "2025-06-20", clockDay: "2025-06-17", canMove: true };

function shell(ui: React.ReactElement, { asOf, today, sim }: { asOf?: string; today: string; sim?: ShellSim | null }) {
  search = new URLSearchParams(asOf ? { as_of: asOf } : {});
  return render(
    <LocaleProvider locale="en">
      <ShellProvider today={today} dataStart="2024-01-01" dataEnd="2025-12-31" synthetic={false} sim={sim}>
        {ui}
      </ShellProvider>
    </LocaleProvider>,
  );
}

describe("band with simulation mode off (nothing changes)", () => {
  it("shows nothing on today", () => {
    const { container } = shell(<ReplayBanner />, { today: "2026-11-17" });
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the replay band on another day, not the simulation band", () => {
    shell(<ReplayBanner />, { today: "2026-11-17", asOf: "2025-06-16" });
    expect(screen.getByRole("status")).toHaveTextContent("Viewing 16/06/2025 as it looked then");
    expect(screen.queryByTestId("sim-band")).toBeNull();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/");
  });
});

describe("band with simulation mode on", () => {
  it("is always shown on the simulated day, without a back link", () => {
    shell(<ReplayBanner />, { today: SIM.clockDay, sim: SIM });
    expect(screen.getByTestId("sim-band")).toHaveTextContent("Simulated day: 17/06/2025 · run 7f3a2b · our estimates · no email is sent");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("names the viewed day and links back to the simulated day", () => {
    shell(<ReplayBanner />, { today: SIM.clockDay, sim: SIM, asOf: "2025-06-15" });
    expect(screen.getByTestId("sim-band")).toHaveTextContent("viewing 15/06/2025");
    expect(screen.getByRole("link", { name: "Back to the simulated day" })).toHaveAttribute("href", "/");
  });
});

describe("clock stepper", () => {
  it("steps back but not past the simulated day, and offers Time pass and Jump", () => {
    shell(<SimClock sim={SIM} asOf={SIM.clockDay} />, { today: SIM.clockDay, sim: SIM });
    expect(screen.getByRole("button", { name: "Previous day" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Next day" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Time pass/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /Jump to day/ })).toBeEnabled();
    expect(screen.getByText("day 4 / 7")).toBeInTheDocument();
  });

  it("cannot pass time on the last day", () => {
    const last = { ...SIM, clockDay: SIM.end };
    shell(<SimClock sim={last} asOf={last.clockDay} />, { today: last.clockDay, sim: last });
    expect(screen.getByRole("button", { name: /Time pass/ })).toBeDisabled();
  });
});
