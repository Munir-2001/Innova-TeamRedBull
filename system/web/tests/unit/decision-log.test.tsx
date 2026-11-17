import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DecisionLog } from "@/components/events/decision-log";
import { DecisionEntry, EventsMeta } from "@/lib/api/events";
import { makeT } from "@/lib/i18n/translate";

const LIVE = { id: 7, at: "2026-11-17T09:30:00Z", actor: "planner@test", planner_action: "accept", reason: "", proposal: "chase" };
const SIM = { ...LIVE, id: 8, sim_id: "7f3a2b9c00112233" };

describe("decision log in simulation mode (#51)", () => {
  it("names the simulation of a decision recorded in one, in English", () => {
    render(<DecisionLog entries={[DecisionEntry.parse(SIM)]} t={makeT("en")} />);
    expect(screen.getByRole("list")).toHaveTextContent("Recorded in simulation 7f3a2b");
  });

  it("and in Italian", () => {
    render(<DecisionLog entries={[DecisionEntry.parse(SIM)]} t={makeT("it")} />);
    expect(screen.getByRole("list")).toHaveTextContent("Registrata nella simulazione 7f3a2b");
  });

  it("says nothing for a live decision (no sim_id, or null)", () => {
    render(<DecisionLog entries={[DecisionEntry.parse(LIVE), DecisionEntry.parse({ ...LIVE, id: 9, sim_id: null })]} t={makeT("en")} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("list")).not.toHaveTextContent("simulation");
  });

  it("EventsMeta takes sim_id and stays valid without it", () => {
    const meta = { export_date: "2025-12-31", synthetic: true, tables: [], risk: { scored_by: "x", selection: "y" } };
    expect(EventsMeta.parse(meta).sim_id).toBeUndefined();
    expect(EventsMeta.parse({ ...meta, sim_id: "7f3a2b9c00112233" }).sim_id).toBe("7f3a2b9c00112233");
  });
});
