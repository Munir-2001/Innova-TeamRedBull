"""Turns the simulation into the exact tables of `docs/reference/data-dictionary.md`.

Column names and types follow the dictionary. Everything that describes the END state
(`d_due`, `d_received`, `days_*`, `late_*`, ...) is computed at the export date, exactly like
the real ERP export; replay code must not trust it before it happened.
"""

import json
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa

from innova_agent.fixtures.catalog import INNOVA_ADDRESS, SupplierProfile
from innova_agent.fixtures.scenario import Row, Sim, line_key, po_ref
from innova_agent.workdays import add_working_days, working_days_between

ROME = ZoneInfo("Europe/Rome")
PREDICTIONS_FROM = date(2025, 4, 1)  # dictionary §5: scores only for the test period
INTERNAL_PRODUCTION_ACCOUNT = "19010001"
PRODUCTS = ("PDC-A08", "PDC-A12", "PDC-B16", "PDC-B20", "HYD-M10", "HYD-M14")
LATE_DAYS = 7
DATE = pa.date32()
STR = pa.string()
F64 = pa.float64()
I64 = pa.int64()
I32 = pa.int32()
BOOL = pa.bool_()
TS = pa.timestamp("us")


@dataclass(frozen=True)
class Table:
    dest: str  # file relative to DATA_DIR; ".duckdb" files hold several tables
    name: str
    schema: pa.Schema
    rows: list[Row]

    def to_arrow(self) -> pa.Table:
        return pa.Table.from_pylist(self.rows, schema=self.schema)


def _schema(*fields: tuple[str, pa.DataType]) -> pa.Schema:
    return pa.schema(list(fields))


PO_LINES = _schema(
    ("order_code", STR), ("a", STR), ("s", STR), ("n", STR), ("r", STR), ("supplier", STR),
    ("supplier_group", STR), ("item", STR), ("warehouse", STR), ("qty", F64), ("price", F64),
    ("line_value", F64), ("closed_flag", STR), ("d_order", DATE), ("d_original", DATE),
    ("d_due", DATE), ("d_first_receipt", DATE), ("d_received", DATE), ("n_receipts", I64),
    ("qty_received", F64), ("lt_planned_days", I64), ("lt_actual_days", I64),
    ("days_late_vs_original", I64), ("days_late_vs_due", I64), ("received", BOOL),
    ("late_vs_original", BOOL), ("late_vs_due", BOOL), ("date_changed", BOOL),
    ("date_pushed_out", BOOL), ("days_moved", I64), ("partial_delivery", BOOL),
    ("short_quantity", BOOL),
)  # fmt: skip
PRODUCTION_ORDERS = _schema(
    ("order_code", STR), ("a", STR), ("s", STR), ("n", STR), ("r", STR), ("account", STR),
    ("subcontracted", BOOL), ("item", STR), ("warehouse", STR), ("qty", F64),
    ("closed_flag", STR), ("d_order", DATE), ("d_plan_start", DATE), ("d_plan_end", DATE),
    ("d_original", DATE), ("d_due", DATE), ("d_first_receipt", DATE), ("d_completed", DATE),
    ("qty_produced", F64), ("days_late_vs_original", I64), ("days_late_vs_due", I64),
    ("late_vs_original", BOOL), ("date_changed", BOOL),
)  # fmt: skip
PRODUCTION_COMPONENTS = _schema(
    ("a", STR), ("s", STR), ("n", STR), ("r", STR), ("production_order", STR),
    ("component", STR), ("qty_required", F64), ("d_needed", DATE), ("d_first_issue", DATE),
    ("d_issued", DATE), ("qty_issued", F64), ("days_issue_vs_needed", I64),
)  # fmt: skip
PROD_CUSTOMER_CHAIN = _schema(
    ("prod_order", STR), ("a", STR), ("s", STR), ("n", STR), ("r", STR), ("product", STR),
    ("subcontracted", BOOL), ("prod_due", DATE), ("d_completed", DATE),
    ("prod_days_late", I64), ("prod_late7", BOOL), ("n_components", I64),
    ("n_components_late_supply", I64), ("max_days_component_late", I64),
    ("late_suppliers", STR), ("customer_line", STR), ("customer", STR), ("d_requested", DATE),
    ("d_confirmed", DATE), ("d_shipped", DATE), ("cust_days_late_vs_requested", I64),
    ("cust_days_late_vs_confirmed", I64), ("cust_late7_requested", BOOL),
    ("cust_late7_confirmed", BOOL),
)  # fmt: skip
EMAILS = _schema(
    ("email_id", I32), ("message_id", STR), ("thread_id", STR), ("labels", STR),
    ("sent_at", pa.timestamp("us", tz="Europe/Rome")), ("sender", STR), ("recipients", STR),
    ("cc", STR), ("subject", STR), ("in_reply_to", STR), ("n_attachments", I32),
    ("attachments", STR), ("body", STR), ("size", I64), ("error", STR),
)  # fmt: skip
EMAIL_ANNOTATIONS = _schema(
    ("email_id", I64), ("thread_id", STR), ("sent_at", pa.timestamp("ns")), ("direction", STR),
    ("supplier_tag", STR), ("supplier", STR), ("subject", STR), ("po_refs", STR),
    ("n_po_refs", I64), ("item_refs", STR), ("dates_mentioned", STR), ("weeks_mentioned", STR),
    ("event_type", STR), ("event_quote", STR), ("reason_category", STR), ("reason_quote", STR),
    ("n_attachments", I64), ("attachments", STR), ("linked_po", BOOL), ("note", STR),
)  # fmt: skip
EMAIL_ORDER_LINKS = _schema(
    ("email_id", I64), ("thread_id", STR), ("a", STR), ("s", STR), ("n", STR), ("items", STR),
    ("method", STR), ("confidence", STR),
)  # fmt: skip
EMAIL_LLM_NOTES = _schema(
    ("email_id", I32), ("model", STR), ("event_type", STR), ("reason_category", STR),
    ("reason_summary", STR), ("new_delivery_date", DATE), ("order_numbers", STR),
    ("item_codes", STR), ("affects_delivery", STR), ("confidence", F64), ("raw_json", STR),
    ("processed_at", TS), ("prompt_version", STR), ("n_context", I64), ("top_chars", I64),
)  # fmt: skip
PREDICTIONS = _schema(
    ("order_code", STR), ("a", STR), ("s", STR), ("n", STR), ("r", STR), ("supplier", STR),
    ("item", STR), ("d_order", TS), ("d_original", TS),
    ("d_received", TS), ("target_late7", I64), ("target_days_late", I64),
    ("p_late_order_time", pa.float32()), ("p_late_with_emails", pa.float32()),
    ("pred_days_late", pa.float32()),
)  # fmt: skip
REF_SUPPLIERS = _schema(("supplier", STR), ("name", STR))
REF_ITEMS = _schema(("item", STR), ("description", STR), ("uom", STR))
KEY_FIELDS: tuple[tuple[str, pa.DataType], ...] = (("a", STR), ("s", STR), ("n", STR), ("r", STR))
TRUTH_PO_LINES = _schema(*KEY_FIELDS, ("is_late7", BOOL), ("slipped", BOOL))
TRUTH_PROMISES = _schema(*KEY_FIELDS, ("promised_date", DATE), ("known_on", DATE), ("source", STR))
TRUTH_EMAILS = _schema(("email_id", I64), ("kind", STR))

ANALYTICS_DB = "innova_analytics.duckdb"
TRUTH_DB = "truth/ground_truth.duckdb"

OUTBOUND_EVENTS = {
    "po_sent": "purchase_order",
    "reminder": "solicitation",
    "expedite": "expedite_request",
    "status_check": "status_request",
    "cancellation": "cancellation",
    "reply": "reply",
}
# kind -> (link method, confidence)
LINK_METHODS = {
    "delay": ("po_yy_format", "high"),
    "ack": ("thread_inheritance", "medium"),
    "status_reply": ("thread_inheritance", "medium"),
    "question": ("supplier_item_open", "low"),
    "proposal": ("supplier_item_open", "medium"),
}
ATTACHMENTS = {
    "po_sent": "ordine.pdf",
    "confirmation": "conferma_ordine.pdf",
    "shipping": "ddt.pdf",
    "price_update": "listino.pdf",
    "certificate": "certificato.pdf",
}


def _days(later: date | None, earlier: date | None) -> int | None:
    return (later - earlier).days if later and earlier else None


def _po_line_row(line: Row, group: str) -> Row:
    receipts: list[date] = line["receipts"]
    complete = line["status"] == "closed"
    d_received = receipts[-1] if complete else None
    d_due = line["erp_promise"] or line["d_original"]
    late_orig = _days(d_received, line["d_original"])
    late_due = _days(d_received, d_due)
    return {
        "order_code": line["order_code"],
        **dict(zip(("a", "s", "n", "r"), line_key(line), strict=True)),
        "supplier": line["supplier"],
        "supplier_group": group,
        "item": line["item"],
        "warehouse": "01",
        "qty": line["qty"],
        "price": line["price"],
        "line_value": round(line["qty"] * line["price"], 2),
        "closed_flag": "C" if line["status"] == "open" else "S",
        "d_order": line["d_order"],
        "d_original": line["d_original"],
        "d_due": d_due,
        "d_first_receipt": receipts[0] if receipts else None,
        "d_received": d_received,
        "n_receipts": len(receipts),
        "qty_received": line["qty_received"],
        "lt_planned_days": _days(line["d_original"], line["d_order"]),
        "lt_actual_days": _days(d_received, line["d_order"]),
        "days_late_vs_original": late_orig,
        "days_late_vs_due": late_due,
        "received": complete,
        "late_vs_original": None if late_orig is None else late_orig > LATE_DAYS,
        "late_vs_due": None if late_due is None else late_due > LATE_DAYS,
        "date_changed": d_due != line["d_original"],
        "date_pushed_out": d_due > line["d_original"],
        "days_moved": (d_due - line["d_original"]).days,
        "partial_delivery": len(receipts) > 1,
        "short_quantity": complete and line["qty_received"] < line["qty"],
    }


def _production(sim: Sim, rng: random.Random) -> tuple[list[Row], list[Row], list[Row]]:
    """Production orders grouped by the week the component is needed (≈2 per week)."""
    lines_by_key = {line_key(x): x for x in sim.lines}
    buckets: dict[tuple[int, int, int], list[Row]] = {}
    for alloc in sim.allocations:
        iso = alloc["d_needed"].isocalendar()
        buckets.setdefault((iso.year, iso.week, rng.randint(0, 1)), []).append(alloc)
    orders: list[Row] = []
    components: list[Row] = []
    chain: list[Row] = []
    export = sim.cfg.export_date
    for idx, (_bucket, allocs) in enumerate(sorted(buckets.items())):
        plan_start = min(a["d_needed"] for a in allocs)
        a, n = str(plan_start.year), str(30001 + idx)
        code = f"H{a}{int(n):08d} /{a[2:]}"
        comp_rows = []
        for alloc in allocs:
            line = lines_by_key[line_key(alloc["line"])]
            received = line["receipts"][-1] if line["status"] == "closed" else None
            issued = max(alloc["d_needed"], add_working_days(received, 1)) if received else None
            issued = issued if issued and issued <= export else None
            comp_rows.append(
                {
                    "a": a, "s": "1", "n": n, "r": "1", "production_order": code,
                    "component": line["item"], "qty_required": line["qty"],
                    "d_needed": alloc["d_needed"], "d_first_issue": issued, "d_issued": issued,
                    "qty_issued": line["qty"] if issued else 0.0,
                    "days_issue_vs_needed": _days(issued, alloc["d_needed"]),
                    "_supplier": line["supplier"],
                }
            )  # fmt: skip
        plan_end = add_working_days(plan_start, 5)
        lateness = [c["days_issue_vs_needed"] or 0 for c in comp_rows]
        all_issued = all(c["d_issued"] for c in comp_rows)
        d_due = plan_end + timedelta(days=max(0, max(lateness)))
        completed = (
            add_working_days(max(c["d_issued"] for c in comp_rows), 2) if all_issued else None
        )
        completed = completed if completed and completed <= export else None
        product = rng.choice(PRODUCTS)
        late_orig = _days(completed, plan_end)
        orders.append(
            {
                "order_code": code, "a": a, "s": "1", "n": n, "r": "1",
                "account": INTERNAL_PRODUCTION_ACCOUNT, "subcontracted": False, "item": product,
                "warehouse": "PF", "qty": float(rng.randint(10, 50)),
                "closed_flag": "S" if completed else "C",
                "d_order": plan_start - timedelta(days=20), "d_plan_start": plan_start,
                "d_plan_end": plan_end, "d_original": plan_end, "d_due": d_due,
                "d_first_receipt": completed, "d_completed": completed,
                "qty_produced": float(rng.randint(10, 50)) if completed else 0.0,
                "days_late_vs_original": late_orig, "days_late_vs_due": _days(completed, d_due),
                "late_vs_original": None if late_orig is None else late_orig > LATE_DAYS,
                "date_changed": d_due != plan_end,
            }
        )  # fmt: skip
        late_comps = [c for c in comp_rows if (c["days_issue_vs_needed"] or 0) > 0]
        requested = plan_end + timedelta(days=rng.randint(5, 15))
        confirmed = requested + timedelta(days=rng.randint(0, 5))
        shipped = add_working_days(completed, 2) if completed else None
        shipped = shipped if shipped and shipped <= export else None
        req_late, conf_late = _days(shipped, requested), _days(shipped, confirmed)
        chain.append(
            {
                "prod_order": code, "a": a, "s": "1", "n": n, "r": "1", "product": product,
                "subcontracted": False, "prod_due": d_due, "d_completed": completed,
                "prod_days_late": late_orig,
                "prod_late7": None if late_orig is None else late_orig > LATE_DAYS,
                "n_components": len(comp_rows), "n_components_late_supply": len(late_comps),
                "max_days_component_late": max(lateness) if lateness else 0,
                "late_suppliers": "|".join(sorted({c["_supplier"] for c in late_comps})) or None,
                "customer_line": f"R{a}{50001 + idx:08d} /{a[2:]}·1",
                "customer": f"2100{rng.randint(1000, 1999)}",
                "d_requested": requested, "d_confirmed": confirmed, "d_shipped": shipped,
                "cust_days_late_vs_requested": req_late, "cust_days_late_vs_confirmed": conf_late,
                "cust_late7_requested": None if req_late is None else req_late > LATE_DAYS,
                "cust_late7_confirmed": None if conf_late is None else conf_late > LATE_DAYS,
            }
        )  # fmt: skip
        components.extend({k: v for k, v in c.items() if k != "_supplier"} for c in comp_rows)
    return orders, components, chain


def _predictions(sim: Sim, profiles: dict[str, SupplierProfile], rng: random.Random) -> list[Row]:
    """Order-time score from supplier history and lead time only (no outcome peeking);
    the with-emails score is deliberately leaky, as documented for the real file."""
    rows = []
    for line in sim.lines:
        if line["d_order"] < PREDICTIONS_FROM or line["status"] == "cancelled":
            continue
        complete = line["status"] == "closed"
        received = line["receipts"][-1] if complete else None
        days_late = _days(received, line["d_original"])
        lead_wd = working_days_between(line["d_order"], line["d_original"])
        p_order = 0.05 + 1.2 * profiles[line["supplier"]].late_rate
        p_order += (0.08 if lead_wd < 20 else 0.0) + rng.gauss(0, 0.1)
        p_order = min(0.99, max(0.01, p_order))
        target = None if days_late is None else int(days_late > LATE_DAYS)
        p_mail = min(0.99, max(0.01, 0.6 * (target or 0) + 0.4 * p_order + rng.gauss(0, 0.05)))

        def ts(d: date | None) -> datetime | None:
            return datetime.combine(d, datetime.min.time()) if d else None

        rows.append(
            {
                "order_code": line["order_code"], "a": line["a"], "s": line["s"],
                "n": line["n"], "r": line["r"], "supplier": line["supplier"],
                "item": line["item"], "d_order": ts(line["d_order"]),
                "d_original": ts(line["d_original"]), "d_received": ts(received),
                "target_late7": target, "target_days_late": days_late,
                "p_late_order_time": round(p_order, 4), "p_late_with_emails": round(p_mail, 4),
                "pred_days_late": round(p_order * 12, 2),
            }
        )  # fmt: skip
    return rows


def _email_tables(
    sim: Sim, profiles: dict[str, SupplierProfile]
) -> tuple[list[Row], list[Row], list[Row], list[Row]]:
    intermediary = next((p for p in sim.suppliers if p.is_intermediary), None)
    by_id = {e["email_id"]: e for e in sim.emails}
    emails, annotations, links, notes = [], [], [], []
    position: dict[str, int] = {}
    for e in sim.emails:
        supplier = profiles[e["supplier"]]
        sender_profile = intermediary if e["via_agent"] and intermediary else supplier
        inbound = e["inbound"]
        party = f"{sender_profile.tag}@redacted.invalid"
        attachment = ATTACHMENTS.get(e["kind"])
        parent = by_id.get(e["in_reply_to"]) if e["in_reply_to"] else None
        lines: list[Row] = e["lines"]
        refs = sorted({po_ref(x) for x in lines})
        position[e["thread_id"]] = position.get(e["thread_id"], 0) + 1
        emails.append(
            {
                "email_id": e["email_id"], "message_id": f"<{e['email_id']}@redacted.invalid>",
                "thread_id": e["thread_id"], "labels": "INBOX" if inbound else "SENT",
                "sent_at": e["sent_at"].replace(tzinfo=ROME),
                "sender": party if inbound else INNOVA_ADDRESS,
                "recipients": INNOVA_ADDRESS if inbound else party, "cc": None,
                "subject": e["subject"],
                "in_reply_to": f"<{parent['email_id']}@redacted.invalid>" if parent else None,
                "n_attachments": 1 if attachment else 0, "attachments": attachment,
                "body": e["body"], "size": len(e["body"]) + (40_000 if attachment else 0),
                "error": None,
            }
        )  # fmt: skip
        note = e["note"]
        event = note["event_type"] if note else OUTBOUND_EVENTS.get(e["kind"], "other")
        annotations.append(
            {
                "email_id": e["email_id"], "thread_id": e["thread_id"], "sent_at": e["sent_at"],
                "direction": "supplier_to_innova" if inbound else "innova_to_supplier",
                "supplier_tag": sender_profile.tag if inbound else supplier.tag,
                "supplier": sender_profile.account if inbound else supplier.account,
                "subject": e["subject"], "po_refs": "|".join(refs) or None,
                "n_po_refs": len(refs),
                "item_refs": None if e["whole_po"] else "|".join(x["item"] for x in lines) or None,
                "dates_mentioned": "|".join(d.isoformat() for d in e["dates"]) or None,
                "weeks_mentioned": None, "event_type": event,
                "event_quote": e["body"].split("\n")[1][:120] if "\n" in e["body"] else None,
                "reason_category": note["reason_category"] if note else None,
                "reason_quote": None, "n_attachments": 1 if attachment else 0,
                "attachments": attachment, "linked_po": bool(lines), "note": None,
            }
        )  # fmt: skip
        method, confidence = LINK_METHODS.get(e["kind"], ("order_word_number", "high"))
        for (a, s, n), po_lines in _group_by_po(lines).items():
            items = None if e["whole_po"] else "|".join(x["item"] for x in po_lines)
            links.append(
                {
                    "email_id": e["email_id"], "thread_id": e["thread_id"], "a": a, "s": s,
                    "n": n, "items": items, "method": method, "confidence": confidence,
                }
            )  # fmt: skip
        if note:
            notes.append(_note_row(e, note, lines, position[e["thread_id"]]))
    return emails, annotations, links, notes


def _group_by_po(lines: list[Row]) -> dict[tuple[str, str, str], list[Row]]:
    grouped: dict[tuple[str, str, str], list[Row]] = {}
    for line in lines:
        grouped.setdefault((line["a"], line["s"], line["n"]), []).append(line)
    return grouped


def _note_row(e: Row, note: Row, lines: list[Row], n_context: int) -> Row:
    new_date: date | None = note.get("new_delivery_date")
    payload: dict[str, Any] = {
        "event_type": note["event_type"],
        "new_delivery_date": new_date.isoformat() if new_date else None,
        "affects_delivery": note["affects_delivery"],
    }
    return {
        "email_id": e["email_id"],
        "model": "qwen2.5:14b",
        "event_type": note["event_type"],
        "reason_category": note["reason_category"],
        "reason_summary": note["summary"],
        "new_delivery_date": new_date,
        "order_numbers": "|".join(sorted({x["order_code"] for x in lines})) or None,
        "item_codes": "|".join(x["item"] for x in lines) or None,
        "affects_delivery": note["affects_delivery"],
        "confidence": note["confidence"],
        "raw_json": json.dumps(payload),
        "processed_at": e["sent_at"] + timedelta(days=1),
        "prompt_version": "v2",
        "n_context": n_context,
        "top_chars": 2000,
    }


def build_tables(sim: Sim) -> list[Table]:
    rng = random.Random(sim.cfg.seed + 1)
    profiles = {p.account: p for p in sim.suppliers}
    orders, components, chain = _production(sim, rng)
    emails, annotations, links, notes = _email_tables(sim, profiles)
    po_rows = [_po_line_row(x, profiles[x["supplier"]].group) for x in sim.lines]
    return [
        Table(ANALYTICS_DB, "po_lines", PO_LINES, po_rows),
        Table(ANALYTICS_DB, "production_orders", PRODUCTION_ORDERS, orders),
        Table(ANALYTICS_DB, "production_components", PRODUCTION_COMPONENTS, components),
        Table(ANALYTICS_DB, "prod_customer_chain", PROD_CUSTOMER_CHAIN, chain),
        Table("emails/emails.parquet", "emails", EMAILS, emails),
        Table("emails/email_annotations.parquet", "email_annotations", EMAIL_ANNOTATIONS,
              annotations),
        Table("emails/email_order_links.parquet", "email_order_links", EMAIL_ORDER_LINKS, links),
        Table("emails/email_llm_notes.parquet", "email_llm_notes", EMAIL_LLM_NOTES, notes),
        Table("model/predictions_test.parquet", "predictions", PREDICTIONS,
              _predictions(sim, profiles, rng)),
        Table("reference/suppliers.parquet", "suppliers", REF_SUPPLIERS,
              [{"supplier": p.account, "name": p.name} for p in sim.suppliers]),
        Table("reference/items.parquet", "items", REF_ITEMS,
              [{"item": c, "description": d, "uom": u} for c, (d, u) in sim.items.items()]),
        Table(TRUTH_DB, "truth_po_lines", TRUTH_PO_LINES, sim.truth_po_lines),
        Table(TRUTH_DB, "truth_promises", TRUTH_PROMISES, sim.truth_promises),
        Table(TRUTH_DB, "truth_emails", TRUTH_EMAILS,
              [{"email_id": e["email_id"], "kind": e["kind"]} for e in sim.emails]),
    ]  # fmt: skip
