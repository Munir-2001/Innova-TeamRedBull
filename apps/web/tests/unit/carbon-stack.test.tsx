import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CarbonStack, carbonCopies } from "@/components/line-detail/carbon-stack";
import type { PromisePoint } from "@/lib/api/schemas";
import { LocaleProvider } from "@/lib/i18n/client";

afterEach(cleanup);

const p = (date: string, known_on: string, source: PromisePoint["source"] = "email"): PromisePoint => ({
  date,
  known_on,
  source,
  email_id: source === "email" ? 1 : null,
});

describe("carbonCopies", () => {
  it("puts the newest promise on the white sheet and earlier ones on the yellow then pink copy", () => {
    const copies = carbonCopies([p("2025-06-26", "2025-06-10"), p("2025-06-19", "2025-05-07"), p("2025-06-12", "2025-05-02", "erp")]);
    expect(copies.visible.map((c) => [c.date, c.copy])).toEqual([
      ["2025-06-26", "sheet"],
      ["2025-06-19", "yellow"],
      ["2025-06-12", "pink"],
    ]);
    expect(copies.hidden).toBe(0);
  });

  it("marks each copy as a slip or a pull-in against the copy underneath", () => {
    const copies = carbonCopies([p("2025-06-19", "2025-05-07"), p("2025-06-26", "2025-06-10"), p("2025-06-24", "2025-06-20")]);
    expect(copies.visible.map((c) => c.change)).toEqual(["earlier", "later", null]);
  });

  it("keeps three copies and counts the rest", () => {
    const many = ["01", "02", "03", "04", "05"].map((d, i) => p(`2025-07-${d}`, `2025-05-0${i + 1}`));
    const copies = carbonCopies(many);
    expect(copies.visible).toHaveLength(3);
    expect(copies.visible[0].date).toBe("2025-07-05");
    expect(copies.hidden).toBe(2);
  });

  it("does not mutate its input", () => {
    const input = [p("2025-06-19", "2025-05-07"), p("2025-06-26", "2025-06-10")];
    const snapshot = JSON.stringify(input);
    carbonCopies(input);
    expect(JSON.stringify(input)).toBe(snapshot);
  });
});

describe("CarbonStack", () => {
  it("renders the latest promise typed and earlier ones struck through", () => {
    render(
      <LocaleProvider locale="en">
        <CarbonStack promises={[p("2025-06-19", "2025-05-07"), p("2025-06-26", "2025-06-10")]} asOf="2025-06-30" />
      </LocaleProvider>,
    );
    expect(screen.getByText("26/06/2025")).toBeTruthy();
    const earlier = screen.getByText(/19\/06\/2025/);
    expect(earlier.closest("s")).toBeTruthy();
    expect(screen.getByText(/Superseded promise/)).toBeTruthy();
    expect(screen.getByRole("list", { name: "Promise copies, newest first" })).toBeTruthy();
  });

  it("says so when the supplier has not promised anything", () => {
    render(
      <LocaleProvider locale="en">
        <CarbonStack promises={[]} asOf="2025-06-30" />
      </LocaleProvider>,
    );
    expect(screen.getByText("No promise yet")).toBeTruthy();
  });

  it("speaks Italian by default and counts hidden copies", () => {
    const many = ["01", "02", "03", "04", "05"].map((d, i) => p(`2025-07-${d}`, `2025-05-0${i + 1}`));
    render(<CarbonStack promises={many} asOf="2025-07-30" />);
    expect(screen.getByText("Ultima promessa")).toBeTruthy();
    expect(screen.getByText("+2 promesse precedenti")).toBeTruthy();
    expect(screen.getAllByText(/posticipata/).length).toBeGreaterThan(0);
  });
});
