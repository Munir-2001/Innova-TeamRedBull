/** #12: the supplier reliability chip, the one-line reason, the T2 note and the email text schema. */
import { describe, expect, it } from "vitest";

import { EmailText, EventCard, EventsMeta, ImpactLink } from "@/lib/api/events";
import { localized, supplierLateChip, t2Text } from "@/lib/events";
import { makeT } from "@/lib/i18n/translate";

const EN = makeT("en");
const IT = makeT("it");

const CARD = {
  key: "announced-12",
  source: "announced",
  event_id: 12,
  as_of: "2025-06-16",
  po_line: { a: "2025", s: "", n: "1370", r: "1" },
  order_code: "O202500001370 /1",
  item: "F900100A",
  supplier: "19019374",
  urgency: "High",
  action: "ask_partial",
  reason: "1 customer lines would ship late.",
  priority: 1,
  worst_slack: -3,
  customer_lines_hit: 1,
  customers_hit: 1,
  prod_orders_hit: 1,
  short_qty: 9,
  partial_qty: 4,
  partial_by: "2025-07-01",
  link_by_hand: false,
  drafted: true,
  new_arrival: "2025-07-09",
  d_original: "2025-06-24",
  delay_days: 15,
  p_late: null,
  expected_slip_days: null,
  top_reasons: null,
  estimated: false,
};

describe("supplier reliability chip", () => {
  it("shows the late share in the UI language, with the basis as a title", () => {
    const card = EventCard.parse({ ...CARD, supplier_late_share: 0.28, supplier_lines: 25, supplier_p80_slip_days: 6 });
    expect(supplierLateChip(card, IT)).toEqual({
      text: "ritardi 28%",
      title: "28% delle 25 righe ricevute da questo fornitore è arrivato oltre 7 giorni dopo la data originale",
    });
    expect(supplierLateChip(card, EN)?.text).toBe("late 28%");
  });

  it("is hidden without history", () => {
    expect(supplierLateChip(EventCard.parse(CARD), IT)).toBeNull();
    expect(supplierLateChip(EventCard.parse({ ...CARD, supplier_late_share: 0, supplier_lines: 0 }), EN)).toBeNull();
  });

  it("an older agent without the fields still parses (defaults)", () => {
    const card = EventCard.parse(CARD);
    expect(card.reason_line).toBeNull();
    expect(card.supplier_poor).toBe(false);
    expect(card.supplier_lines).toBe(0);
  });
});

describe("one-line reason", () => {
  it("is the agent's it/en text, picked by the UI language", () => {
    const card = EventCard.parse({
      ...CARD,
      reason_line: {
        it: "Serve all'ordine di produzione H2025 /1234 il 12/11/2025, arriva il 19/11/2025, margine cliente −3 giorni.",
        en: "Needed by production order H2025 /1234 on 12/11/2025, arrives 19/11/2025, customer margin −3 days.",
      },
    });
    expect(card.reason_line && localized(card.reason_line, IT)).toMatch(/^Serve all'ordine/);
    expect(card.reason_line && localized(card.reason_line, EN)).toMatch(/customer margin −3 days\.$/);
  });
});

describe("T2 in the impact tree", () => {
  const base = {
    level: 1,
    need_item: "F900100A",
    demand_source: "as_built",
    pa: "2025",
    ps: "",
    pn: "1",
    pr: "1",
    prod_code: "H202500000001 /1",
    prod_item: "FP1",
    qty_needed: 4,
    need_date: "2025-07-02",
    cover_base: null,
    cover_new: null,
    delay_days: 7,
    d_plan_start: null,
    d_plan_end: null,
    new_completion: null,
    ca: null,
    cn: null,
    cr: null,
    customer: null,
    customer_due: null,
    customer_link_source: "mrp",
    customer_slack: -3,
    hit: true,
    confidence: "high",
  };

  it("names the days and the source", () => {
    const l = ImpactLink.parse({ ...base, t2_days: 2, t2_source: "median" });
    expect(t2Text(l, IT)).toBe("spedizione 2 giorni inclusa (mediana)");
    expect(t2Text(l, EN)).toBe("incl. 2 days to ship (median)");
    expect(t2Text(ImpactLink.parse({ ...base, t2_days: 8, t2_source: "p80" }), EN)).toBe("incl. 8 days to ship (p80)");
  });

  it("says nothing without T2 (and an older agent defaults to none)", () => {
    const l = ImpactLink.parse(base);
    expect(l.t2_days).toBe(0);
    expect(l.t2_source).toBe("none");
    expect(t2Text(l, IT)).toBeNull();
  });
});

describe("email text", () => {
  it("is off unless the agent says so", () => {
    const meta = EventsMeta.parse({
      export_date: "2025-12-31",
      synthetic: true,
      tables: [],
      risk: { scored_by: "tuned_train_only", selection: "top_k=50" },
    });
    expect(meta.show_email_text).toBe(false);
  });

  it("parses the text payload", () => {
    expect(EmailText.parse({ key: "announced-1", email_id: "90001", body: "Buongiorno" }).body).toBe("Buongiorno");
    expect(() => EmailText.parse({ key: "announced-1", email_id: "90001" })).toThrow();
  });
});
