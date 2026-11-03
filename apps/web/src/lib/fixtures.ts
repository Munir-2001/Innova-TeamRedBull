/**
 * Synthetic fixtures for /dev/ui and unit tests. Invented values only — no Innova data,
 * no real people or companies. Validated against the API schemas in tests.
 */
import type { FollowUp, InboxItem, Kpi, LineDetail, LineRow, SupplierRow } from "@/lib/api/schemas";

export const FIXTURE_AS_OF = "2025-06-30";

const supplier = { account: "19010017", name: "Alfa Componenti Termici S.r.l.", group: "1901" };
const foreign = { account: "19020045", name: "Northbridge Compressors Ltd", group: "1902" };

function line(over: Partial<LineRow> & Pick<LineRow, "key" | "display" | "state">): LineRow {
  return {
    a: "2025",
    s: "OF",
    n: "00412",
    r: "10",
    order_code: "O202500000412 /25",
    supplier,
    item: { code: "VLV-1102", description: "Electronic expansion valve" },
    qty: 200,
    d_order: "2025-05-12",
    need_date: "2025-07-03",
    need_wd: 3,
    promise: { date: "2025-07-02", source: "email", known_on: "2025-05-15", previous: null },
    gap_wd: -1,
    risk: { score: 22, reasons: [] },
    downstream: { prod_orders: 2, customer_lines: 1 },
    last_email: {
      email_id: 1001,
      sent_at: "2025-06-24T09:12:00+02:00",
      direction: "supplier_to_innova",
      summary: "Supplier confirms delivery for 2 July.",
    },
    thread: { state: "closed", since: null },
    ...over,
  };
}

export const FIXTURE_LINES: LineRow[] = [
  line({
    key: "2025-OF-00398-10",
    display: "25/00398·10",
    state: "overdue",
    need_date: "2025-06-24",
    need_wd: -4,
    promise: { date: "2025-06-26", source: "email", known_on: "2025-06-10", previous: "2025-06-19" },
    gap_wd: 2,
    risk: {
      score: 86,
      reasons: [
        { code: "overdue", text: "Past the promised date with no shipping notice" },
        { code: "promise_slipped", text: "Revised promise already slipped once" },
      ],
    },
    last_email: { email_id: 1002, sent_at: "2025-06-10T14:03:00+02:00", direction: "supplier_to_innova", summary: "Delay: raw material shortage, new date 26 June." },
    thread: { state: "waiting_on_supplier", since: "2025-06-25" },
  }),
  line({
    key: "2025-OF-00405-20",
    display: "25/00405·20",
    state: "confirmed_late",
    supplier: foreign,
    item: { code: "CMP-1003", description: "Scroll compressor 4" },
    qty: 50,
    need_date: "2025-07-08",
    need_wd: 6,
    promise: { date: "2025-07-21", source: "email", known_on: "2025-05-28", previous: null },
    gap_wd: 9,
    risk: { score: 71, reasons: [{ code: "promise_after_need", text: "Promise is 9 wd after the need date" }] },
    downstream: { prod_orders: 3, customer_lines: 2 },
    last_email: { email_id: 1003, sent_at: "2025-05-28T10:40:00+01:00", direction: "supplier_to_innova", summary: "Order confirmed, delivery 21 July." },
  }),
  line({
    key: "2025-OF-00421-10",
    display: "25/00421·10",
    state: "awaiting_confirmation",
    item: { code: "GSK-1504", description: "EPDM gasket 5" },
    qty: 500,
    d_order: "2025-06-20",
    need_date: "2025-07-15",
    need_wd: 11,
    promise: { date: null, source: null, known_on: null, previous: null },
    gap_wd: null,
    risk: { score: null, reasons: [{ code: "no_confirmation", text: "No confirmation after 6 wd" }] },
    downstream: { prod_orders: 0, customer_lines: 0 },
    last_email: { email_id: 1004, sent_at: "2025-06-25T08:30:00+02:00", direction: "innova_to_supplier", summary: "Reminder: please confirm order." },
    thread: { state: "waiting_on_supplier", since: "2025-06-25" },
  }),
  line({ key: "2025-OF-00412-10", display: "25/00412·10", state: "confirmed_on_time" }),
];

export const FIXTURE_LINE_DETAIL: LineDetail = {
  ...FIXTURE_LINES[0],
  warehouse: "MP01",
  price: 41.5,
  received_on: null,
  promises: [
    { date: "2025-06-19", known_on: "2025-05-07", source: "email", email_id: 990 },
    { date: "2025-06-26", known_on: "2025-06-10", source: "email", email_id: 1002 },
  ],
  timeline: [
    { id: "erp-1", at: "2025-05-02T00:00:00+02:00", kind: "erp", event: "order_placed", title: "Order placed", summary: "200 pcs, planned for 19 June", confidence: null, email_id: null },
    { id: "e-980", at: "2025-05-02T09:15:00+02:00", kind: "email_out", event: "solicitation", title: "Purchase order sent", summary: null, confidence: "high", email_id: 980 },
    { id: "e-990", at: "2025-05-07T11:02:00+02:00", kind: "email_in", event: "order_confirmation", title: "Order confirmation", summary: "Supplier confirms delivery on 19 June.", confidence: "high", email_id: 990 },
    { id: "e-1002", at: "2025-06-10T14:03:00+02:00", kind: "email_in", event: "delay_notice", title: "Delay notice", summary: "Raw material shortage; new delivery date 26 June.", confidence: "medium", email_id: 1002 },
    { id: "e-1010", at: "2025-06-25T09:00:00+02:00", kind: "email_out", event: "solicitation", title: "Status request", summary: "Planner asks for a shipping date.", confidence: "high", email_id: 1010 },
  ],
  downstream_detail: {
    prod_orders: [
      { prod_order: "OP25-10031", product: "HP-12-MONO", d_needed: "2025-06-27", prod_due: "2025-07-04" },
      { prod_order: "OP25-10044", product: "HP-08-MONO", d_needed: "2025-07-02", prod_due: "2025-07-09" },
    ],
    customer_lines: [{ customer_line: "OC25-5012/10", customer: "Cliente Demo 07", d_requested: "2025-07-10", d_confirmed: "2025-07-14" }],
  },
  followups: [],
};

const lite = (l: LineRow) => ({
  key: l.key,
  display: l.display,
  supplier: l.supplier,
  item: l.item,
  qty: l.qty,
  need_date: l.need_date,
  state: l.state,
});

export const FIXTURE_FOLLOWUPS: FollowUp[] = [
  {
    id: "fu-1",
    status: "to_approve",
    trigger: "no_reply",
    trigger_label: "No reply for 3 wd · reminder 1",
    stage: "reminder_1",
    priority: 210,
    line: lite(FIXTURE_LINES[0]),
    language: "it",
    subject: "Sollecito – Ordine 25/00398·10 – VLV-1102",
    body: "Buongiorno,\nvi abbiamo scritto il 25/06 per l'ordine 25/00398·10, articolo VLV-1102 (200 pz).\nLa data che ci avete comunicato è il 26/06/2025 e la merce non risulta spedita.\nPotete inviarci la data di spedizione?\nGrazie,\nUfficio Acquisti Innova",
    facts: { po: "25/00398·10", line: "10", item: "VLV-1102", qty: 200, need_date: "2025-06-24", last_promise: "2025-06-26" },
    created_on: "2025-06-30",
    thread: [
      { email_id: 1002, sent_at: "2025-06-10T14:03:00+02:00", direction: "supplier_to_innova", summary: "Delay: raw material shortage, new date 26 June." },
      { email_id: 1010, sent_at: "2025-06-25T09:00:00+02:00", direction: "innova_to_supplier", summary: "Planner asks for a shipping date." },
    ],
  },
  {
    id: "fu-2",
    status: "to_approve",
    trigger: "promise_after_need",
    trigger_label: "Promise after need date",
    stage: "first",
    priority: 255,
    line: lite(FIXTURE_LINES[1]),
    language: "en",
    subject: "Order 25/00405·20 – item CMP-1003 – request to expedite",
    body: "Hello,\nfor order 25/00405·20, item CMP-1003 (50 pcs), we need the goods by 8 July 2025.\nYour confirmation says 21 July 2025.\nCan you bring delivery forward or ship a partial quantity?\nThank you,\nInnova Purchasing",
    facts: { po: "25/00405·20", line: "20", item: "CMP-1003", qty: 50, need_date: "2025-07-08", last_promise: "2025-07-21" },
    created_on: "2025-06-27",
    thread: [{ email_id: 1003, sent_at: "2025-05-28T10:40:00+01:00", direction: "supplier_to_innova", summary: "Order confirmed, delivery 21 July." }],
  },
];

export const FIXTURE_INBOX: InboxItem[] = [
  {
    line: lite(FIXTURE_LINES[1]),
    thread_id: "T-2025/OF/405",
    since: "2025-06-26",
    age_wd: 2,
    emails: [{ email_id: 1020, sent_at: "2025-06-26T16:20:00+01:00", event_type: "partial_delivery", summary: "Offers 25 pcs on 9 July and the balance a week later." }],
    suggested_reply: { language: "en", body: "Hello,\nthank you — 25 pcs on 9 July works for us. Please confirm the date for the balance.\nInnova Purchasing" },
  },
];

export const FIXTURE_SUPPLIERS: SupplierRow[] = [
  { ...supplier, customer_deliveries_affected: 3, open_lines: 6, at_risk: 2, received_lines: 41, late_rate: 0.22, median_reply_wd: 1.5, confirmation_lag_wd: 2.0, warning_lead_wd: 3.5, revised_promise_reliability: 0.71 },
  { ...foreign, customer_deliveries_affected: 1, open_lines: 4, at_risk: 1, received_lines: 18, late_rate: 0.39, median_reply_wd: 3.0, confirmation_lag_wd: 4.5, warning_lead_wd: 1.0, revised_promise_reliability: 0.5 },
];

export const FIXTURE_KPIS: Record<"to_approve" | "waiting_on_supplier" | "waiting_on_us" | "at_risk", Kpi> = {
  to_approve: { value: 12, delta: 3, series: [6, 8, 7, 9, 11, 9, 9, 12] },
  waiting_on_supplier: { value: 18, delta: -2, series: [22, 21, 19, 23, 20, 19, 20, 18] },
  waiting_on_us: { value: 7, delta: 0, series: [4, 5, 6, 6, 8, 7, 7, 7] },
  at_risk: { value: 23, delta: 5, series: [14, 15, 17, 16, 15, 18, 18, 23] },
};
