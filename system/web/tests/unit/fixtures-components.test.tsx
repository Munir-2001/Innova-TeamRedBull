import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GapBadge } from "@/components/data/gap-badge";
import { RelDate } from "@/components/data/rel-date";
import { RiskBar } from "@/components/data/risk-bar";
import { StatePill, StateDot, TonePill } from "@/components/data/state";
import { EmptyState } from "@/components/data/empty-state";
import { PageIntro } from "@/components/data/page-intro";
import { promiseChartModel, PromiseChart } from "@/components/line-detail/promise-chart";
import { nextIndex } from "@/components/table/data-table";
import { LocaleProvider } from "@/lib/i18n/client";
import { LineDetail, LineRow } from "@/lib/api/schemas";
import { FIXTURE_AS_OF, FIXTURE_LINE_DETAIL, FIXTURE_LINES } from "@/lib/fixtures";

function English({ children }: { children: React.ReactNode }) {
  return <LocaleProvider locale="en">{children}</LocaleProvider>;
}

const renderEn = (ui: React.ReactElement) => render(ui, { wrapper: English });

describe("fixtures follow the API contract", () => {
  it("parse with the zod schemas", () => {
    FIXTURE_LINES.forEach((l) => LineRow.parse(l));
    LineDetail.parse(FIXTURE_LINE_DETAIL);
  });
});

describe("display components", () => {
  it("StatePill and StateDot label the state", () => {
    renderEn(
      <>
        <StatePill state="overdue" />
        <StateDot state="confirmed_on_time" />
        <TonePill tone="wait">Waiting</TonePill>
      </>,
    );
    expect(screen.getByText("Overdue")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Confirmed on time" })).toBeInTheDocument();
    expect(screen.getByText("Waiting")).toHaveClass("tint-wait");
  });

  it("RiskBar shows a meter or 'no score'", () => {
    const { rerender } = renderEn(<RiskBar score={86.4} reason="Overdue" />);
    expect(screen.getByRole("meter", { name: "Risk score" })).toHaveAttribute("aria-valuenow", "86");
    expect(screen.getByText("Overdue")).toBeInTheDocument();
    rerender(<RiskBar score={null} reason="No confirmation" />);
    expect(screen.getByText("no score")).toBeInTheDocument();
  });

  it("RelDate shows relative and absolute dates", () => {
    const { container, rerender } = renderEn(<RelDate date="2025-07-03" asOf={FIXTURE_AS_OF} previous="2025-06-26" />);
    // the superseded promise shows through as a carbon impression (decorative) and is announced as text
    expect(container).toHaveTextContent("in 3 wd· 03/07/2025");
    expect(screen.getByText("was 26/06/2025, now")).toHaveClass("sr-only");
    expect(container.querySelector("[aria-hidden]")).toHaveTextContent("26/06/2025");
    rerender(<RelDate date={null} asOf={FIXTURE_AS_OF} />);
    expect(container).toHaveTextContent("—");
  });

  it("GapBadge describes lateness", () => {
    const { rerender } = renderEn(<GapBadge gapWd={9} />);
    expect(screen.getByLabelText("9 working days late")).toHaveTextContent("+9wd");
    rerender(<GapBadge gapWd={-2} />);
    expect(screen.getByLabelText("2 working days early")).toBeInTheDocument();
    rerender(<GapBadge gapWd={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("renders Italian by default (no provider)", () => {
    const { container } = render(
      <>
        <StatePill state="overdue" />
        <RiskBar score={null} />
        <GapBadge gapWd={9} />
        <RelDate date="2025-07-03" asOf={FIXTURE_AS_OF} />
      </>,
    );
    expect(screen.getByText("Scaduto")).toBeInTheDocument();
    expect(screen.getByText("nessun punteggio")).toBeInTheDocument();
    expect(screen.getByLabelText("9 giorni lavorativi di ritardo")).toHaveTextContent("+9gg lav.");
    expect(container).toHaveTextContent("tra 3 gg lav.· 03/07/2025");
  });

  it("EmptyState and PageIntro", () => {
    render(
      <>
        <EmptyState title="Nothing at risk" description="All good" />
        <PageIntro sentence="23 lines at risk." stats={[{ label: "overdue", value: 6, tone: "late" }]} />
      </>,
    );
    expect(screen.getByText("Nothing at risk")).toBeInTheDocument();
    expect(screen.getByText("6")).toHaveClass("text-late");
  });
});

describe("promise chart", () => {
  it("maps dates left to right and marks slips", () => {
    const model = promiseChartModel({
      orderDate: FIXTURE_LINE_DETAIL.d_order,
      needDate: FIXTURE_LINE_DETAIL.need_date,
      asOf: FIXTURE_AS_OF,
      receivedOn: null,
      promises: FIXTURE_LINE_DETAIL.promises,
    });
    expect(model.x("2025-05-12")).toBeLessThan(model.x("2025-06-30"));
    expect(model.slips).toHaveLength(1);
    expect(model.slips[0].later).toBe(true);
  });

  it("renders an accessible summary", () => {
    render(
      <LocaleProvider locale="en">
        <PromiseChart orderDate="2025-05-02" needDate="2025-06-24" asOf={FIXTURE_AS_OF} receivedOn="2025-06-27" promises={FIXTURE_LINE_DETAIL.promises} />
      </LocaleProvider>,
    );
    expect(screen.getByRole("img", { name: /2 promises; latest 26\/06\/2025 vs need 24\/06\/2025/ })).toBeInTheDocument();
    expect(screen.getByText("Received 27/06/2025")).toBeInTheDocument();
  });

  it("renders in Italian by default", () => {
    render(<PromiseChart orderDate="2025-05-02" needDate="2025-06-24" asOf={FIXTURE_AS_OF} receivedOn={null} promises={[]} />);
    expect(screen.getByRole("img", { name: /Nessuna promessa del fornitore; fabbisogno 24\/06\/2025/ })).toBeInTheDocument();
  });
});

describe("table keyboard", () => {
  it.each([
    [0, "j", 5, 1],
    [4, "j", 5, 4],
    [2, "k", 5, 1],
    [0, "ArrowUp", 5, 0],
    [3, "Home", 5, 0],
    [1, "End", 5, 4],
    [1, "x", 5, null],
    [0, "j", 0, null],
  ])("from %i key %s (n=%i) -> %s", (current, key, count, expected) => {
    expect(nextIndex(current, key, count)).toBe(expected);
  });
});
